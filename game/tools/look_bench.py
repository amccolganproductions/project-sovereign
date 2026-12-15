"""Look bench: reproducible screenshots and perf numbers of THIS checkout's code.

Built for the settlement-tier graphics overhaul (castle grounds, towns,
villages, the roadside camp, the overworld) and meant to be reused by any
epic that needs before/after pictures. One command:

    <MAIN>/backend/.venv/Scripts/python.exe <checkout>/game/tools/look_bench.py --label baseline

where <checkout> is the worktree (or the main checkout) whose code is to be
rendered. What it does, in order:

1. Takes a pristine BOOTED copy of a world the way run_probes.py does
   (select_world_db: --world/--world-db, else backend/db/probe_testbed.json).
   The booted master comes from the probe runner's cache in the MAIN checkout
   when that cache already holds this code's key (copied, never opened);
   otherwise run_probes.boot_master boots one into this bench's own scratch.
   The copy gets the world's meta/params and terrain rasters but NOT its
   tier3 layout caches or portraits, so every layout and castle plan on
   screen is built by THIS checkout's backend code — unless --world-caches
   (below).
2. Boots this checkout's backend on :8010 over the copy with
   scenario_harness.ScenarioServer (MAIN venv python, SOVEREIGN_NO_LLM,
   graceful /api/quit on the way out).
3. Chooses the scenes deterministically (sorted ids) — or reuses a pinned
   scenes.json — and computes fixed camera poses.
4. Runs game/tools/look_bench.mjs, which serves this checkout's game/ with
   vite on :5174 from the MAIN checkout's node_modules (no junction, no
   install) and drives headless Chromium through the Playwright library.
5. Writes <out>/<scene>__<pose>.png + .json per shot, scenes.json (the ids
   and the resolved poses, reusable with --scenes), perf.json and perf.md,
   console.log (the page) and backend.log.

Ports 8000 and 5173 belong to the user's live game and are refused outright.
Scratch (the world copy, the boot cache, vite's pre-bundled deps) goes to
$SOVEREIGN_PROBE_WORK_DIR/look_bench when that is set, else
<checkout>/backend/db/look_bench_tmp/ (git-ignored by backend/db/*_tmp/).
The world copy is deleted at the end unless --keep-work.

Scene pinning: by default a run whose output is not the baseline itself
reuses <out-root>/baseline/scenes.json when it exists, so an "after" run
shoots the same places from the same poses. --fresh forces a new selection,
--scenes FILE pins to any scenes.json. A pinned run replays the selection's
prefetch list first (the forts whose grounds were generated while
searching), so the world state it renders is the same as the baseline's.

Game STATES (--state NAME[,NAME]): instead of the places, shoot MOMENTS with
the UI up — muster, wait-turning, riding, halt, camp, hud-home, hud-panel,
parley-open, prompt, atlas-route, county-card. Each staging (a fresh
world copy and its own boot) is put in place with the game's own code
(game/tools/look_bench_states.py: muster_scenario's cast, journey_amend_probe's
ride-out, the planner's HTTP calls) and the browser half drives the rest the
way a player would (the JourneyBar's Edit route and The evening, the HUD's
buttons with /api/tick held in flight, idle pulses sent by the driver since the
client's own pulse loop is off under webdriver by design). Every shot writes a
PNG and a JSON of the DOM rects, their overlaps and the world labels on screen;
states.json sums the run up. --state implies --show-ui. Shots of the overworld
states are repeated at --wide-sizes.

    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --state muster --label muster

County and road (the county-atlas overhaul's before/after set): `county` is the
player's HOME county (the one the HUD's location chain names) and `county_coast`
the first county holding a coastal harbour town (`coastal: true` on the
/api/world/overworld rows; not the home county if another exists). Each is shot
from wide (the tier's own opening view), oblique, castle, town, landmark and low
poses; the coast adds `shore`. Targets are resolved once from the county payload
and written to scenes.json as absolute (x, z), so a rerun pinned to it is
identical. `road` (optional: only with --only road) stages a riding journey on
its own world copy BEFORE the boot (look_bench_states stage "road": a
destination whose road rides a King's Road stretch and crosses a river, the
column parked 28 units short of the crossing), then enters the road tier and
shoots poses about the lead rider: follow, close, high, side, crossing. It runs
as a second pass (a second boot) after the other scenes; scenes.json, perf.md
and console-road.log / backend-road.log cover it. A pose whose alpha / beta /
radius is null takes the tier's OPENING value (read off the live camera and the
rig's preset); `radiusFrac` scales the opening radius.

    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --label county-before         --world <world id> --only county,county_coast,road --no-weather         --backend-port 8011 --vite-port 5175

Options: --label, --out, --world, --world-db, --scenes, --fresh,
--only KEY[,KEY], --place KEY[,KEY...], --census, --gfx low|medium|high,
--size WxH, --engine webgl2|auto,
--swiftshader, --show-ui, --daynight, --no-presence, --no-weather, --hour H,
--camp-party IDS, --settle-ms, --pose-settle-ms, --max-scan, --keep-work,
--reuse-work, --world-caches, --pick-check, --dress, --select-only, --node,
--eval, --add-poses, --state NAME[,NAME], --wide-sizes WxH[,WxH],
--max-pulses N, --zfight, --zfight-mode depth|orbit, --zfight-frames N,
--zfight-plant, --zfight-no-static.

THE WORLD'S OWN CASTLES (--world-caches): by default the copy leaves the
world's assets/tier3 caches behind, which is right for comparing CODE — both
runs solve every plan afresh. But a castle the player has walked into is not
a fresh solve: its keep was MATERIALIZED from the plan cached at the time
(its rooms are in the DB), and today's code may solve a different plan for
the same fort (the grammar moved on, or the cached plan won a later attempt;
Crowsnest in farrowdalefell-ef6159 is a cached h_plan and a re-solved
long_house). Without the caches such a keep's rooms are drawn under the
re-solved plan's exterior. --world-caches copies the world's *_plan.json and
*_layout.json into the copy (read-only on the world; heightmaps and
portraits untouched), so what is shot is what the player sees. With
--reuse-work they are copied over the kept copy again. Use it for a player's
report; leave it off for a code-vs-code comparison of generation.

Z-FIGHTING (--zfight; game/tools/look_bench_zfight.mjs holds the detail): a
still shot cannot see a flicker, so every pose is also rendered with time
frozen and only the depth mapping jittered, and the pixels that change are
depth conflicts — written as <shot>.zfight.png (a heat map) and
<shot>.zfight.json (the patches, and the meshes a pick names in each). Every
scene also gets a static scan of coplanar overlapping faces,
<scene>.zstatic.json, and the run a zfight.md. --zfight implies no presence,
no weather and the noon light. --zfight-plant plants panel pairs at known
gaps first (the detector's own check). On any branch:

    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --zfight \\
        --scenes <a scenes.json> --label zf --backend-port P --vite-port Q

THE INN (the Living Inn: --only inn_taproom,inn_chamber,inn_yard): one staging,
one boot for all three (look_bench_states stage "inn": inn_scenario's county inn
on a performer night, the clock inside the set, the lord stood in the taproom
and a minute ticked so the patrons sit and the performer takes a stool). The
taproom is shot wide, oblique, on the performer (auto 'mesh:<wisp core>' with
`front`: the camera before the body as it faces), the same body with each of the
other instruments (the client's window.__sovereignPerform hook), the listeners,
the counter's wheel (hover 'station:service bar' + right click), the room picker
and a booking; the chamber and the yard wide, oblique and about the lord. The
inn is minted by the staging, so these scenes are chosen afresh even on a pinned
run. Pair with --eval on a file returning the wisps' `wispProbe()` to log who
plays and how far each listener has turned.

OPEN COUNTRY (Living Places, epic 2: --only wild, or wild_forest,wild_riverbank,...
one key per biome: wild_forest wild_plains wild_scrubland wild_hills wild_foothills
wild_mountainside wild_highland_pass wild_riverbank wild_wetlands wild_coastline
wild_beach wild_cliffs): the open-air scene of the first wilderness point of each
biome, in id order. The scenes are minted on the world copy BEFORE the server opens
(stage_wild: db/open_country.ensure_point_scene, idempotent, the same call the game
makes on a point's first entry), then shot like the camp is: wide and oblique from
the interior rig's home, `ground` close on the player, and — where the scene has water
(the payload's `scene.water_bearing`) — `water`, from the clearing's far side looking
toward it, and `floor_menu`, a right click on the open ground (the wild's Forage / Fish /
Walk / Sit by the water rows, with their minutes, open in the context menu: the shot's
JSON carries the menu's text). Day and night are two runs of the same command: `--hour 12` and
`--hour 22 --daynight` (the world copy's clock is set before the boot, as the camp's
is). A biome the world has no point of is noted and dropped. They are optional like
the inn's rooms: only when --only names them.

OPEN COUNTRY'S LANDMARKS (--only landmark, or landmark_hunters_cabin, landmark_fishing_shack,
landmark_charcoal_kiln, landmark_lighthouse, landmark_mine_shaft, landmark_shepherds_hut):
the first landmark of each kind in id order (stage_landmark; a world with none of a kind
gets one of its unbuilt landmarks RELABELLED on the copy), its purpose-built interior
made by the server on the first read, the lord in its entrance room. Poses: `wide`,
`here`, and one per piece LANDMARK_SCENES names (the net, the hide, the antlers, the coil,
the kiln, the great lamp, a pit prop, a hurdle), each aimed at that asset's own
coordinates from the side it faces, on its own storey. --date YYYY-MM-DD sets the copy's
calendar day (a January date and --query 'sky=snow&skyStrength=0.9' shoot the open
country under snow: bare broadleaf, frosted conifers, white ground); --hour 22 --daynight
is how the great lamp is seen burning.

OPEN COUNTRY ON REAL TERRAIN (the Open Country look spike: --only place, or
place_lighthouse, place_hunters_cabin, place_shepherds_hut; generalised to any
wilderness biome or landmark kind with `--place KEY[,KEY...]` and `--census`):
a wild HOST — the landmark standing in its own country, on the server's real
heightmap (db/wild_map.py), drawn by the outdoor renderer (game/src/world/wild)
inside the interior tier. Each spike key is staged on the copy BEFORE the boot
by wild_map.stage_spike_place(conn, kind) -> host id (kind: Lighthouse |
Hunter's Cabin | Shepherd's Hut, its SPIKE table), while `--place KEY[,KEY...]`
(case-insensitive, or slug form such as `hunters-cabin`) and `--census` stage
any biome in db/open_country.BIOMES or landmark kind in db/open_country.KINDS
via db/wild_stage.stage_place(conn, key), and the lord stands in its wild room.
Poses: `wide` (the establishing shot over the landmark), `approach` (eye level on the
road or track coming in, looking at the landmark), `here` and `slope` (the lord's feet on
the ground, close and low), `cliff` where the place has one (over the cliff edge, looking
down at the sea), `floor_menu` (a right click on the terrain: Move here, Sit, Lie and the
wild's own rows), `walk` (the lord walks the approach with the first soul there at his
heels: the companions' lane on the terrain) and `inside` (the lord in the landmark's
threshold room, the shell lifted). `--census` stages and shoots every biome and
landmark kind that db/wild_stage.census(conn) reports present with ONE pose per
place (`approach`), at the given `--hour`, and writes `census.json` (`places`
and `missing`) into the run's output folder. Every shot's JSON carries `wild`:
each body's feet against the ground under it and the shell's lift. Noon, dusk,
night and winter are four runs: `--hour 12`, `--hour 18 --daynight`,
`--hour 22 --daynight`, and `--date 1066-01-15 --query 'sky=snow&skyStrength=0.9'`.
`--ab` adds the settlement tier's `town` and `village` to the same run, at the
same hour, for the side-by-side.

    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --only place --ab \
        --hour 12 --label place-noon --backend-port 8023 --vite-port 5187
    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --place hunters-cabin,Forest \
        --hour 12 --label place-sample --backend-port 8023 --vite-port 5187
    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --census \
        --hour 12 --label wild-census --backend-port 8023 --vite-port 5187

keep_hall (only when --only names it) is the great hall of the hall-and-tower
fort's keep, the indoor cutaway's home ground; its lot is materialized and its
ids resolved afresh every run. A pinned scenes file may name any keep the same
way ({"tier": "interior", "keep_of": <fort id>, ...}): its poses may aim at
"hall", "keep" (the Keep lot's centre), "battlements" or "courtyard", name the
storey on show with `floor` ("roof", "grade", "top", "battlements",
"courtyard" or a z_level; the tier's scene.metadata.floorView) and copy a
settlement pose's radius/alpha/beta with `like` — the interior roof view from
the very angle the grounds were shot (resolve_keep_hall). Shoot keeps with
--no-presence: a live scene puts the view back on the player's floor.
Town and village houses: `lot_of: <settlement id>` (and `lot_name`), and poses may press
`keys` first (e.g. PageUp to the roof view). The camp scene also gets poses derived from
where its tents stand (past_tent, behind_tent, behind_pavilion, plus close-ups
of the benches and the tent doors), so the prop cutaway is tested on the same
geometry before and after. --hour 22 shoots the camp as it is played: at
night, bedrolls laid (add --daynight for the clock's own light, as the game's
default settings have it). --camp-party seats souls there with the lord, and
each shot's JSON then lists where every body stands (camp__room.json holds
the roster). LOOK_BENCH_PICK="x,y;..." logs the mesh under those pixels.
"""
import argparse
import re
import datetime
import functools
import importlib.util
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))       # <checkout>/game/tools
GAME = os.path.dirname(HERE)                             # <checkout>/game
CHECKOUT = os.path.dirname(GAME)
BACKEND = os.path.join(CHECKOUT, "backend")
DB_DIR = os.path.join(BACKEND, "db")
DRIVER = os.path.join(HERE, "look_bench.mjs")
OUT_ROOT = os.path.join(GAME, "test", "out", "look-bench")

LIVE_PORTS = (8000, 5173)   # the user's live game: never touched
# Open Country's scenes: scene key -> the biome whose first wilderness point
# (in id order) is minted and shot. One key per biome the backend's
# BIOME_LOCATIONS names.
WILD_SCENES = {
    "wild_forest": "Forest", "wild_plains": "Plains", "wild_scrubland": "Scrubland",
    "wild_hills": "Hills", "wild_foothills": "Foothills", "wild_mountainside": "Mountainside",
    "wild_highland_pass": "Highland Pass", "wild_riverbank": "Riverbank",
    "wild_wetlands": "Wetlands", "wild_coastline": "Coastline", "wild_beach": "Beach",
    "wild_cliffs": "Cliffs",
}
# Open Country's purpose-built landmarks (--only landmark, or landmark_hunters_cabin,...):
# scene key -> (the BIOME_LOCATIONS kind, [(the prop to look at, its centre's height,
# the camera's distance, the camera's pitch: low for a wall piece, high to look over a
# forest's crowns at a kiln)]). The first landmark of the kind in id order (stage_landmark;
# a world with none gets one relabelled), its interior built by the server on the first
# read, the player standing in the entrance room.
LANDMARK_SCENES = {
    "landmark_hunters_cabin": ("Hunter's Cabin", [("Antler Trophy", 1.95, 3.2, 1.1), ("Stretched Hide", 0.75, 3.4, 1.1)]),
    "landmark_fishing_shack": ("Fishing Shack", [("Fishing Net", 1.35, 3.6, 1.1), ("Rope Coil", 0.2, 2.6, 1.1)]),
    "landmark_charcoal_kiln": ("Charcoal Burner's Kiln", [("Charcoal Kiln", 0.8, 7.5, 0.7)]),
    "landmark_lighthouse": ("Lighthouse", [("Great Lamp", 1.2, 4.2, 1.1)]),
    "landmark_mine_shaft": ("Mine Shaft", [("Pit Prop", 1.1, 4.2, 1.1)]),
    "landmark_shepherds_hut": ("Shepherd's Hut", [("Hurdle Pen", 0.55, 3.6, 1.1)]),
}
# Open Country on real terrain (the look spike): scene key -> the kind handed to
# the server's wild_map.stage_spike_place(conn, kind), which stages the place on
# the world copy and returns its wild host's id. `--place` and `--census` extend
# PLACE_SCENES at runtime and record their keys in WILD_STAGE_KEYS so stage_place
# routes them through db/wild_stage.stage_place(conn, key) while the three spike
# scenes keep using wild_map.stage_spike_place(conn, kind).
PLACE_SCENES = {
    "place_lighthouse": "Lighthouse",
    "place_hunters_cabin": "Hunter's Cabin",
    "place_shepherds_hut": "Shepherd's Hut",
}
WILD_STAGE_KEYS = {}
SCENE_ORDER = ("overworld_home", "grounds_hall_tower", "grounds_quadrangle",
               "town", "village", "keep_hall", "keep_desk", "camp", *WILD_SCENES, *LANDMARK_SCENES,
               *PLACE_SCENES,
               "county", "county_coast", "road",
               "inn_taproom", "inn_chamber", "inn_yard", "inn_cellar")
# Shot only when --only names them: opening a keep materializes its lot
# (castle generation, tens of seconds), which the default set never needed;
# the road needs a second world copy with a journey riding and its own boot,
# and so do the inn's three rooms (one staging, one boot for all three). The
# wild scenes need this branch's backend (db/open_country) to mint them.
OPTIONAL_SCENES = ("keep_hall", "keep_desk", "road", "inn_taproom", "inn_chamber", "inn_yard", "inn_cellar",
                   *WILD_SCENES, *LANDMARK_SCENES, *PLACE_SCENES)
# Scenes that need the world STAGED before the backend boots (a journey riding:
# look_bench_states.stage), so they are shot in a pass of their own on a fresh
# copy. key -> the staging kind look_bench_states knows. `county_journey` (a
# pinned scene only: the county the staged road's column rides through, tier
# county) shoots the county map's live route and party bead on the same
# staging as the road.
STAGED_SCENES = {"road": "road", "county_journey": "road",
                 # The Living Inn: look_bench_states stage "inn" (inn_scenario's
                 # county inn on a performer night, the clock inside the set).
                 "inn_taproom": "inn", "inn_chamber": "inn", "inn_yard": "inn",
                 "inn_cellar": "inn"}
# Stagings whose scenes share ONE pass (one copy, one boot) when several are asked.
SHARED_STAGINGS = ("inn",)
HALF_PI = math.pi / 2

# Fixed poses. A town's or village's "wide" pose is the tier's own opening
# view (SettlementTier: radius size*0.52 about the centre, where betaFor()
# gives a pitch of ~0.76); castle grounds are small (110-185 m), so theirs
# pulls back to take in the whole bailey. The overworld's is its home view
# (HOME_RADIUS 340, pitch ~0.90); the camp's is InteriorTier's opening
# radius. The oblique poses are about as low as each rig's betaClose lets a
# player go, and swung 37 degrees off due south.
WIDE_RADIUS_FRAC = {"grounds": 0.95, "town": 0.52, "village": 0.52}
# The overworld: its home view, a closer look at the seat's county (about
# where a player reads individual markers), and the same close view with the
# mouse resting on the marker nearest the seat and the HUD shown, so the
# hover name and the map key are in the picture. The hover recipe is resolved
# by the driver from scene.metadata.mapMarkers; a tier that lists none gets
# the mouse on the seat itself.
OVERWORLD_POSES = [
    {"name": "wide", "auto": "overworld-home", "radius": 340.0, "alpha": -HALF_PI, "beta": 0.90},
    {"name": "close", "auto": "overworld-home", "radius": 150.0, "alpha": -HALF_PI, "beta": 0.95},
    {"name": "hover", "auto": "overworld-home", "radius": 150.0, "alpha": -HALF_PI, "beta": 0.95,
     "hover": "marker", "hoverNear": [30.0, 10.0], "showUi": True},
    # The atlas epic's A/B poses (2026-09-26): the whole map, a coast close-up
    # in kingdom paint, the island county in county paint, the highest massif,
    # one keep close. Targets are world (x, y) -> Babylon (X, Z); the map is
    # 1600x900. coast / island / mountains are aimed at farrowdalefell-ef6159
    # (the user's screenshots): the inner end of its great western gulf, where
    # the red Kingdom of Deep Dor holds both shores; Deep Shaw, the world's
    # one island (Island 1); and the snowfield round its 44-unit summit. On
    # another world they simply look at whatever lies there. Each names its
    # map mode in `before`: the mode outlives the pose that set it.
    {"name": "continent", "target": [800.0, None, 450.0], "radius": 1150.0, "alpha": -HALF_PI,
     "beta": 0.35, "before": "window.__sovereign.mapMode('terrain');"},
    {"name": "coast", "target": [730.0, None, 400.0], "radius": 260.0, "alpha": -HALF_PI,
     "beta": 0.9, "before": "window.__sovereign.mapMode('kingdom');"},
    {"name": "island", "target": [1441.0, None, 118.0], "radius": 220.0, "alpha": -HALF_PI,
     "beta": 0.95, "before": "window.__sovereign.mapMode('county');"},
    {"name": "mountains", "target": [1008.0, None, 410.0], "radius": 300.0, "alpha": -HALF_PI,
     "beta": 0.8, "before": "window.__sovereign.mapMode('terrain');"},
    {"name": "castle", "auto": "marker:fort", "radius": 70.0, "alpha": -HALF_PI, "beta": 1.05,
     "before": "window.__sovereign.mapMode('terrain');"},
]
WIDE_BETA = {"grounds": 0.70, "town": 0.76, "village": 0.76}
OBLIQUE_RADIUS = {"town": 60.0, "village": 55.0}
OBLIQUE_ALPHA = -HALF_PI + 0.65
OBLIQUE_BETA = 1.02


def _load(name):
    """Import backend/db/<name>.py from THIS checkout by path (no package import)."""
    spec = importlib.util.spec_from_file_location(f"look_bench_{name}",
                                                  os.path.join(DB_DIR, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _port_busy(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _pids_listening(port):
    """PIDs listening on 127.0.0.1:<port> (Windows netstat)."""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                             text=True, timeout=20).stdout
    except Exception:
        return set()
    pids = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
            pids.add(parts[4])
    return pids


def _kill_listener(port, what):
    """Last resort: a server we started still holds its port after shutdown."""
    for pid in _pids_listening(port):
        print(f"[look-bench] WARNING: {what} still listening on :{port} (pid {pid}) — killing it")
        subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True)


def _git(*args):
    try:
        return subprocess.run(["git", *args], cwd=CHECKOUT, capture_output=True,
                              text=True, timeout=30).stdout.strip()
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# the world copy
# ---------------------------------------------------------------------------

CAMP_STAGE = (
    "import sys, kuzu\n"
    "db = kuzu.Database(sys.argv[1]); conn = kuzu.Connection(db)\n"
    "if sys.argv[2] == '1':\n"
    "    import travel_api\n"
    "    travel_api.ensure_camp(conn)\n"
    "if sys.argv[3]:\n"
    "    conn.execute('MATCH (g:GameState) SET g.current_time = $t', {'t': int(sys.argv[3]) * 60})\n"
    "if len(sys.argv) > 4 and sys.argv[4]:\n"
    "    import datetime\n"
    "    conn.execute('MATCH (g:GameState) SET g.current_date = $d', {'d': datetime.date.fromisoformat(sys.argv[4])})\n"
    "conn.close(); db.close()\n"
)


def stage_world(rp, main_checkout, python_exe, src_db, work, world_caches=False, name="world"):
    """A fresh copy of the BOOTED master under <work>/<name>. Returns (world_dir, how).
    `world_caches`: also the world's cached plans and layouts (copy_world_caches)."""
    key = rp.boot_cache_key(src_db, BACKEND)
    main_entry = os.path.join(main_checkout, "backend", "db", ".probe_cache", key, "world.kuzu")
    if os.path.exists(main_entry):
        master, how = main_entry, f"booted master, probe-cache hit {key} (copied read-only)"
    else:
        # Boot into the bench's own scratch, never into MAIN; keep one entry.
        rp.BOOT_CACHE_KEEP = 1
        master, label = rp.boot_master(python_exe, BACKEND, src_db,
                                       cache_root=os.path.join(work, "boot_cache"),
                                       fallback_dir=os.path.join(work, "boot_fallback"))
        how = f"booted master in bench scratch: {label}"
    world = os.path.join(work, name)
    shutil.rmtree(world, ignore_errors=True)
    os.makedirs(world)
    shutil.copyfile(master, os.path.join(world, "world.kuzu"))
    if os.path.exists(master + ".wal"):
        shutil.copyfile(master + ".wal", os.path.join(world, "world.kuzu.wal"))
    src_dir = os.path.dirname(src_db)
    for name in ("meta.json", "params.json"):
        if os.path.exists(os.path.join(src_dir, name)):
            shutil.copyfile(os.path.join(src_dir, name), os.path.join(world, name))
    if os.path.isdir(os.path.join(src_dir, "assets")):
        # Terrain rasters yes; layout caches (rebuilt by this code) and
        # portraits (never on screen here, 100 MB) no.
        shutil.copytree(os.path.join(src_dir, "assets"), os.path.join(world, "assets"),
                        ignore=shutil.ignore_patterns("tier3", "portraits"))
    if world_caches:
        n = copy_world_caches(src_db, world)
        how += f"; {n} cached plans/layouts from the world (--world-caches)"
    return world, how


def copy_world_caches(src_db, world):
    """--world-caches: the source world's own castle plans and grounds layouts
    (assets/tier3/*_plan.json, *_layout.json) into the staged copy, over any
    the copy already made. Without them this checkout re-solves every plan,
    and a keep the world already MATERIALIZED from its cached plan (its rooms
    are in the DB) is drawn under a different plan's exterior — the grammar
    has moved on since, or the cached plan won a later attempt. Each layout's
    heightmap (*_heightmap.bin) and a fort's solved ground (*_ground.pkl) go
    with them (12-02): a layout served without its heightmap has no terrain,
    and a town house's backdrop (castleBackdrop) then silently draws none.
    Colormaps and portraits are not touched. Read-only on the source."""
    import glob

    src = os.path.join(os.path.dirname(src_db), "assets", "tier3")
    dst = os.path.join(world, "assets", "tier3")
    os.makedirs(dst, exist_ok=True)
    n = 0
    for pattern in ("*_plan.json", "*_layout.json", "*_heightmap.bin", "*_ground.pkl"):
        for path in sorted(glob.glob(os.path.join(src, pattern))):
            shutil.copyfile(path, os.path.join(dst, os.path.basename(path)))
            n += 1
    return n


def stage_camp(python_exe, world, camp=True, hour=None, date=None):
    """The roadside camp exists only once a journey has halted at one; make it
    (travel_api.ensure_camp, idempotent) on the copy BEFORE the server opens it.
    `hour` (0..23) sets the copy's clock to that hour of the same day: the camp
    is a night scene (its bedrolls are stowed 07:00-20:00 and the night dress
    latches only after dark), and a noon shot shows neither. `date` (YYYY-MM-DD)
    sets the copy's calendar day: a winter date is how the open country's snow
    (bare trees, white ground) is shot — with --query sky=snow&skyStrength=0.9."""
    env = dict(os.environ, SOVEREIGN_WORLD_DIR=world, SOVEREIGN_NO_LLM="1",
               PYTHONIOENCODING="utf-8")
    r = subprocess.run([python_exe, "-c", CAMP_STAGE, os.path.join(world, "world.kuzu"),
                        "1" if camp else "0", "" if hour is None else str(int(hour)), date or ""],
                       cwd=BACKEND, env=env, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"camp staging failed:\n{r.stdout}\n{r.stderr}")


# Open Country's scenes exist only once somebody has walked into a point; the
# game mints one on first entry (db/open_country.ensure_point_scene — the plan's
# name: it may take the connection first, as the other ensure_* do, or not, so
# the call is made by its own signature). Idempotent, deterministic ids
# (`<point id>_scene`); the entrance room is read back off the structure.
# Each argument is `scene_key=Biome`; the points are the FIRST of their type by
# id (ORDER BY: Kuzu hands back insertion order otherwise).
WILD_STAGE = (
    "import sys, json, inspect, kuzu\n"
    "db = kuzu.Database(sys.argv[1]); conn = kuzu.Connection(db)\n"
    "from db import open_country\n"
    "out = {}\n"
    "for pair in sys.argv[2:]:\n"
    "    key, biome = pair.split('=', 1)\n"
    "    r = conn.execute('MATCH (p:LocationNode) WHERE p.type = $t RETURN p.id, p.name ORDER BY p.id LIMIT 1', {'t': biome})\n"
    "    if not r.has_next():\n"
    "        out[key] = {'missing': 'no wilderness point of type ' + biome}\n"
    "        continue\n"
    "    pid, pname = r.get_next()\n"
    "    fn = open_country.ensure_point_scene\n"
    "    if len(inspect.signature(fn).parameters) >= 2:\n"
    "        fn(conn, pid)\n"
    "    else:\n"
    "        fn(pid)\n"
    "    sid = pid + '_scene'\n"
    "    rr = conn.execute('MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = $rt RETURN r.id ORDER BY r.id LIMIT 1', {'s': sid, 'rt': 'Room'})\n"
    "    room = rr.get_next()[0] if rr.has_next() else None\n"
    "    out[key] = {'point': pid, 'name': pname, 'scene': sid, 'room': room, 'biome': biome}\n"
    "conn.close(); db.close()\n"
    "print('WILD_STAGED ' + json.dumps(out))\n"
)

# What stage_wild found, key -> {point, name, scene, room, biome} or {missing}.
WILD_INFO = {}


def stage_wild(python_exe, world, keys):
    """Mint the open-air scene of the first wilderness point of each biome in
    `keys` (WILD_SCENES keys) on the world copy BEFORE the server opens it.
    Returns (and records in WILD_INFO) key -> the point, its scene structure and
    the entrance room, or {"missing": why} for a biome the world has no point of."""
    env = dict(os.environ, SOVEREIGN_WORLD_DIR=world, SOVEREIGN_NO_LLM="1",
               PYTHONIOENCODING="utf-8")
    pairs = [f"{k}={WILD_SCENES[k]}" for k in keys]
    r = subprocess.run([python_exe, "-c", WILD_STAGE, os.path.join(world, "world.kuzu"), *pairs],
                       cwd=BACKEND, env=env, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"wild staging failed:\n{r.stdout}\n{r.stderr}")
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("WILD_STAGED ")), None)
    if line is None:
        raise RuntimeError(f"wild staging printed no result:\n{r.stdout}\n{r.stderr}")
    WILD_INFO.update(json.loads(line[len("WILD_STAGED "):]))
    return WILD_INFO


# Open Country's purpose-built landmarks: the first Structure of each kind in id
# order (open_country.kind_of: blob.kind, else the name). A world that has none of
# a kind is not a world without the scene: its first still-unbuilt landmark of any
# kind is RELABELLED (blob.kind, charter_subcategory and name) on the copy before
# the server opens it, and the server then builds the kind's interior on the first
# read, exactly as it would for a landmark born with that kind. Argument pairs are
# `scene_key=Kind`; one Structure is never used for two keys.
LANDMARK_STAGE = (
    "import sys, json, kuzu\n"
    "db = kuzu.Database(sys.argv[1]); conn = kuzu.Connection(db)\n"
    "from db import open_country\n"
    "res = conn.execute(\"MATCH (s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id\")\n"
    "structs = []\n"
    "while res.has_next():\n"
    "    sid, name, blob = res.get_next()\n"
    "    try:\n"
    "        b = json.loads(blob) if blob else {}\n"
    "    except Exception:\n"
    "        b = {}\n"
    "    structs.append((sid, name, b if isinstance(b, dict) else {}))\n"
    "def unbuilt(sid):\n"
    "    r = conn.execute(\"MATCH (s:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1\", {'i': sid})\n"
    "    return not r.has_next()\n"
    "out, used = {}, set()\n"
    "pairs = [p.split('=', 1) for p in sys.argv[2:]]\n"
    "for key, kind in pairs:\n"
    "    hit = next((s for s in structs if s[0] not in used and not s[2].get('wild_scene')\n"
    "                and open_country.kind_of(s[2], s[1]) == kind), None)\n"
    "    if hit:\n"
    "        used.add(hit[0]); out[key] = {'id': hit[0], 'name': hit[1], 'kind': kind, 'relabelled': False}\n"
    "for key, kind in pairs:\n"
    "    if key in out:\n"
    "        continue\n"
    "    hit = next((s for s in structs if s[0] not in used and not s[2].get('wild_scene')\n"
    "                and open_country.kind_of(s[2], s[1]) and unbuilt(s[0])), None)\n"
    "    if hit is None:\n"
    "        out[key] = {'missing': 'no wilderness landmark to stand a ' + kind + ' in'}\n"
    "        continue\n"
    "    sid, name, b = hit\n"
    "    b['kind'] = kind; b['charter_subcategory'] = kind\n"
    "    conn.execute('MATCH (s:LocationNode {id: $i}) SET s.blob = $b, s.name = $n', {'i': sid, 'b': json.dumps(b), 'n': kind})\n"
    "    used.add(sid); out[key] = {'id': sid, 'name': kind, 'kind': kind, 'relabelled': True, 'was': name}\n"
    "conn.close(); db.close()\n"
    "print('LANDMARK_STAGED ' + json.dumps(out))\n"
)

# What stage_landmark found, key -> {id, name, kind, relabelled} or {missing}.
LANDMARK_INFO = {}


def stage_landmark(python_exe, world, keys):
    """Find (or relabel) the landmark Structure of each kind in `keys` (LANDMARK_SCENES
    keys) on the world copy BEFORE the server opens it. Records and returns
    LANDMARK_INFO: key -> {id, name, kind, relabelled}, or {"missing": why}."""
    env = dict(os.environ, SOVEREIGN_WORLD_DIR=world, SOVEREIGN_NO_LLM="1",
               PYTHONIOENCODING="utf-8")
    pairs = [f"{k}={LANDMARK_SCENES[k][0]}" for k in keys]
    r = subprocess.run([python_exe, "-c", LANDMARK_STAGE, os.path.join(world, "world.kuzu"), *pairs],
                       cwd=BACKEND, env=env, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"landmark staging failed:\n{r.stdout}\n{r.stderr}")
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("LANDMARK_STAGED ")), None)
    if line is None:
        raise RuntimeError(f"landmark staging printed no result:\n{r.stdout}\n{r.stderr}")
    LANDMARK_INFO.update(json.loads(line[len("LANDMARK_STAGED "):]))
    return LANDMARK_INFO


# Open Country on real terrain: the server's own spike helper stages the three
# spike places (wild_map.stage_spike_place(conn, kind) -> the wild host's id),
# while `--place` and `--census` stage any biome or landmark kind through
# wild_stage.stage_place(conn, kind) -> (host_id, note) on the copy before boot.
# The wild room (room_role "wild", else style.wild) is where the lord stands;
# the host's other rooms are the landmark's.
PLACE_STAGE = (
    "import sys, json, traceback, kuzu\n"
    "try:\n"
    "    import kuzu_stmt_cache; kuzu_stmt_cache.install()\n"
    "except Exception as exc:\n"
    "    print('[place_stage] kuzu_stmt_cache warning:', exc, file=sys.stderr)\n"
    "db = kuzu.Database(sys.argv[1]); conn = kuzu.Connection(db)\n"
    "from db import wild_map, wild_stage\n"
    "do_census = (sys.argv[2] == '1')\n"
    "census_rows = wild_stage.census(conn) if do_census else []\n"
    "census_by_kind = {r['key']: r for r in census_rows}\n"
    "out = {}\n"
    "for pair in sys.argv[3:]:\n"
    "    key, spec = pair.split('=', 1)\n"
    "    method, kind = spec.split(':', 1)\n"
    "    if do_census and kind in census_by_kind and not census_by_kind[kind]['present'] and kind not in wild_stage.BUILT_BIOME:\n"
    "        note = 'no ' + kind + ' in this world'\n"
    "        out[key] = {'missing': note, 'kind': kind, 'mode': census_by_kind[kind]['mode'],\n"
    "                    'name': None, 'note': note, 'present': False}\n"
    "        continue\n"
    "    try:\n"
    "        if method == 'wild':\n"
    "            hid, note = wild_stage.stage_place(conn, kind)\n"
    "            mode = wild_stage.mode_for_key(kind)\n"
    "            cname = (census_by_kind.get(kind) or {}).get('name')\n"
    "        else:\n"
    "            hid = wild_map.stage_spike_place(conn, kind)\n"
    "            note = ('spike: ' + str(hid)) if hid else ('stage_spike_place(' + kind + ') returned no host')\n"
    "            mode = 'built'\n"
    "            cname = None\n"
    "    except Exception as exc:\n"
    "        traceback.print_exc()\n"
    "        msg = method + '(' + kind + ') failed: ' + repr(exc)\n"
    "        out[key] = {'missing': msg, 'kind': kind, 'note': msg, 'present': False}\n"
    "        continue\n"
    "    if not hid:\n"
    "        why = note or ('stage_spike_place(' + kind + ') returned no host')\n"
    "        out[key] = {'missing': why, 'kind': kind, 'mode': mode, 'name': cname,\n"
    "                    'note': why, 'present': False}\n"
    "        continue\n"
    "    sr = conn.execute(\"MATCH (s:LocationNode {id: $s}) RETURN s.name ORDER BY s.id\", {'s': hid})\n"
    "    sname = sr.get_next()[0] if sr.has_next() else None\n"
    "    rr = conn.execute(\"MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.blob ORDER BY r.id\", {'s': hid})\n"
    "    rooms, wild = [], None\n"
    "    while rr.has_next():\n"
    "        rid, blob = rr.get_next()\n"
    "        try:\n"
    "            b = json.loads(blob) if blob else {}\n"
    "        except Exception:\n"
    "            b = {}\n"
    "        b = b if isinstance(b, dict) else {}\n"
    "        st = b.get('style') if isinstance(b.get('style'), dict) else {}\n"
    "        rooms.append(rid)\n"
    "        if wild is None and (b.get('room_role') == 'wild' or st.get('wild') is True):\n"
    "            wild = rid\n"
    "    out[key] = {'host': hid, 'kind': kind, 'mode': mode, 'name': cname or sname,\n"
    "                'building_name': sname, 'wild_room': wild, 'rooms': rooms,\n"
    "                'note': note, 'present': True}\n"
    "conn.close(); db.close()\n"
    "print('PLACE_STAGED ' + json.dumps({'places': out, 'census': census_rows}))\n"
)

# What stage_place found, key -> {host, kind, mode, name, wild_room, rooms, note} or {missing}.
PLACE_INFO = {}
# --extra-poses: poses appended to every place scene (place_scenes). Each may copy
# another pose's camera with "like": "<name>" and override any field — e.g. the
# same `inside` shot taken again after a `before` that waits, to show motion.
EXTRA_PLACE_POSES = []
CENSUS_INFO = {"rows": []}


def stage_place(python_exe, world, keys, census=False):
    """Stage each Open Country place in `keys` (PLACE_SCENES) on the world copy
    BEFORE the server opens it: through wild_map.stage_spike_place(conn, kind)
    for the three spike `place_*` scenes, or wild_stage.stage_place(conn, kind)
    for `--place` and `--census` keys. Records and returns PLACE_INFO."""
    env = dict(os.environ, SOVEREIGN_WORLD_DIR=world, SOVEREIGN_NO_LLM="1",
               PYTHONIOENCODING="utf-8")
    pairs = [f"{k}={'wild' if k in WILD_STAGE_KEYS else 'spike'}:{PLACE_SCENES[k]}"
             for k in keys]
    r = subprocess.run(
        [python_exe, "-c", PLACE_STAGE, os.path.join(world, "world.kuzu"),
         "1" if census else "0", *pairs],
        cwd=BACKEND, env=env, capture_output=True, text=True, timeout=900,
    )
    if r.returncode != 0:
        raise RuntimeError(f"place staging failed:\n{r.stdout}\n{r.stderr}")
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("PLACE_STAGED ")), None)
    if line is None:
        raise RuntimeError(f"place staging printed no result:\n{r.stdout}\n{r.stderr}")
    data = json.loads(line[len("PLACE_STAGED "):])
    PLACE_INFO.update(data.get("places") or {})
    if census:
        CENSUS_INFO["rows"] = data.get("census") or []
    return PLACE_INFO


# ---------------------------------------------------------------------------
# scene selection and poses
# ---------------------------------------------------------------------------

def plan_archetype(world, fort_id):
    """The archetype of the castle plan the server just cached for this fort."""
    p = os.path.join(world, "assets", "tier3", f"{fort_id}_plan.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        return None, False
    # castle_grammar/sketch.plan_archetype's rule for a plan that names none.
    courts = bool(plan.get("court") or plan.get("courts"))
    return str(plan.get("archetype") or ("quadrangle" if courts else "tower")), courts


def settlement_poses(payload, kind, names=("wide", "oblique")):
    """kind: grounds | town | village. Targets carry y=None: the rig glues its
    focus to the ground, so the driver reads y off the live heightfield.

    `names` picks the poses: wide and oblique (the default), and for castle
    grounds two close looks at the keep — `close` (low and near, where the
    masonry, the dressings and the weathering read) and `north` (the same
    from the north, where the moss grows)."""
    layout = payload["layout"]
    size = float(layout["size"])
    c = size / 2.0
    wide = {"name": "wide", "target": [c, None, c],
            "radius": round(size * WIDE_RADIUS_FRAC[kind], 3),
            "alpha": -HALF_PI, "beta": WIDE_BETA[kind]}
    blds = list(enumerate(layout.get("buildings") or []))
    focus = None
    if kind == "grounds":
        focus = next((b for _i, b in blds if b.get("name") == "Keep"), None)
    elif blds:
        # The heart of the place: the building nearest the buildings'
        # centroid, lowest index on a tie.
        mx = sum(float(b["x"]) for _i, b in blds) / len(blds)
        mz = sum(float(b["z"]) for _i, b in blds) / len(blds)
        focus = min(blds, key=lambda ib: ((float(ib[1]["x"]) - mx) ** 2
                                          + (float(ib[1]["z"]) - mz) ** 2, ib[0]))[1]
    if focus is None:
        fx = fz = c
        radius = 40.0
    else:
        fx, fz = float(focus["x"]), float(focus["z"])
        span = max(float(focus.get("w", 0)), float(focus.get("l", 0)))
        radius = (min(90.0, max(30.0, 1.3 * span + 12.0)) if kind == "grounds"
                  else OBLIQUE_RADIUS[kind])
    oblique = {"name": "oblique", "target": [round(fx, 3), None, round(fz, 3)],
               "radius": round(radius, 3), "alpha": OBLIQUE_ALPHA, "beta": OBLIQUE_BETA,
               "focus": (focus or {}).get("name")}
    close = {"name": "close", "target": [round(fx, 3), None, round(fz, 3)],
             "radius": round(max(24.0, radius * 0.55), 3), "alpha": -HALF_PI + 0.45, "beta": 1.18,
             "focus": (focus or {}).get("name")}
    north = {"name": "north", "target": [round(fx, 3), None, round(fz, 3)],
             "radius": round(max(30.0, radius * 0.75), 3), "alpha": HALF_PI - 0.5, "beta": 1.1,
             "focus": (focus or {}).get("name")}
    table = {"wide": wide, "oblique": oblique, "close": close, "north": north}
    return [table[n] for n in names if n in table]


def keep_hall_scene(fort_id):
    """A keep's great hall — the indoor cutaway's home ground (walls dropping
    to a sill, tall furniture culled on the sight line). The keep's structure
    and room ids are minted when its lot materializes (uuid4), so the scene
    stores only the fort and resolve_keep_hall() finds the rest every run."""
    return {
        "key": "keep_hall", "label": "The great hall of a hall-and-tower keep",
        "tier": "interior", "keep_of": fort_id, "id": None, "standAt": None,
        "poses": [
            {"name": "wide", "target": "hall", "radius": 14.0, "alpha": -HALF_PI, "beta": 0.95},
            {"name": "oblique", "target": "hall", "radius": 9.0,
             "alpha": -HALF_PI + 0.6, "beta": 1.15},
        ],
    }


def keep_desk_scene(fort_id):
    """The lord's writing desk (2026-10-19, the desk's facelift and the
    letters laid on it): the hall-and-tower keep's solar, and its study when
    it has one, framed close from above. Same keep as keep_hall."""
    return {
        "key": "keep_desk", "label": "The lord's writing desk in a hall-and-tower keep",
        "tier": "interior", "keep_of": fort_id, "id": None, "standAt": None,
        "standRoom": "solar",
        "poses": [
            {"name": "solar", "target": "room:solar", "floor": "room:solar",
             "radius": 5.5, "alpha": -HALF_PI + 0.5, "beta": 0.9},
            {"name": "study", "target": "room:study", "floor": "room:study",
             "radius": 5.5, "alpha": -HALF_PI + 0.5, "beta": 0.9},
            {"name": "steward", "target": "room:steward", "floor": "room:steward",
             "radius": 5.5, "alpha": -HALF_PI + 0.5, "beta": 0.9},
        ],
    }


def _ring_centre(room):
    ring = (room.get("polygon") or [[]])[0]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if not ring:
        return None
    return (sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring))


def resolve_keep_hall(srv, scene):
    """Materialize the fort's Keep lot and aim the scene's poses.

    A pose's `target` may be SYMBOLIC, resolved here against the keep's own
    rooms (whose ids are minted afresh each run):
      "hall"        the great hall on the ground floor (keep_hall's home)
      "keep"        the keep's plan origin (= the Keep lot's centre in the
                    settlement tier), at grade
      "battlements" the first wall walk (by z, name, id), at its own floor
      "courtyard"   the first open court, at its floor
      "stairs"      the first stair on the storey over grade (else at
                    grade), at its floor — a stairwell between storeys
      "openroof"    the first room open to its roof (keep_dims open_roof)
    and its `floor` may name a storey: "roof", "grade" (the entrance's),
    "upper" (the one over grade), "top", "battlements" / "courtyard" /
    "stairs" / "openroof" (that room's storey), or a z_level.
    `like` copies radius/alpha/beta from the settlement tier's pose of that
    name for the same fort (settlement_poses), so an interior roof view can
    be shot from exactly the angle the grounds were."""
    fort = scene["keep_of"]
    sp = srv.get(f"/api/world/settlement/{fort}", timeout=900)
    layout = sp["layout"]
    idx = next((i for i, b in enumerate(layout.get("buildings") or []) if b.get("name") == "Keep"), None)
    if idx is None:
        raise RuntimeError(f"keep scene: fort {fort} has no Keep lot")
    sid = srv.get(f"/api/world/settlement/{fort}/lot/{idx}", timeout=900)["structure_id"]
    b = srv.get(f"/api/world/building/{sid}", timeout=300)
    all_rooms = sorted(b.get("rooms") or [], key=lambda r: (r.get("z_level") or 0, str(r.get("name")), str(r.get("id"))))
    ent = next((e.get("room") for e in b.get("entrances") or []), None)
    ent_room = next((r for r in all_rooms if r.get("id") == ent), None)
    grade = (ent_room or {}).get("z_level") or 0
    ground = [r for r in all_rooms if (r.get("z_level") or 0) == grade]
    hall = (next((r for r in ground if "great hall" in str(r.get("name")).lower()), None)
            or next((r for r in ground if "hall" in str(r.get("name")).lower()), None))
    walk = next((r for r in all_rooms if re.search(r"battlement|parapet|walk\b", str(r.get("name")), re.I)), None)
    court = next((r for r in all_rooms if re.search(r"courtyard|\bcourt\b|bailey|garth", str(r.get("name")), re.I)), None)
    # A room open to its roof (backend keep_dims `open_roof`), by plan key.
    open_keys = [o.get("key") for o in ((b.get("building") or {}).get("keep_dims") or {}).get("open_roof") or []]
    openr = next((r for k in open_keys for r in all_rooms
                  if isinstance(r.get("blob"), dict) and r["blob"].get("plan_key") == k), None)
    stairs_all = [r for r in all_rooms if re.search(r"stair", str(r.get("name")), re.I)]
    stair = (next((r for r in stairs_all if (r.get("z_level") or 0) == grade + 1), None)
             or next((r for r in stairs_all if (r.get("z_level") or 0) == grade), None))
    bld = b.get("building") or {}
    targets = {"keep": ((float(bld.get("local_x") or 0.0), float(bld.get("local_y") or 0.0)), grade, 0.0)}
    for name, r in (("hall", hall), ("battlements", walk), ("courtyard", court), ("stairs", stair),
                    ("openroof", openr)):
        c = _ring_centre(r) if r else None
        if c:
            targets[name] = (c, r.get("z_level") or 0, 1.1)
    zs = {(r.get("z_level") or 0) for r in all_rooms}
    floors = {"grade": grade, "top": max(zs) if zs else 0,
              "upper": grade + 1 if grade + 1 in zs else None,
              "battlements": (walk or {}).get("z_level"), "courtyard": (court or {}).get("z_level"),
              "stairs": (stair or {}).get("z_level"), "openroof": (openr or {}).get("z_level")}
    like = {p["name"]: p for p in settlement_poses(sp, "grounds", ("wide", "oblique", "close", "north"))}
    # Any room by name: a pose's "target"/"floor" may be "room:<regex>", and
    # the scene's "standRoom" (a regex) stands the player there instead of
    # the hall (the first match by z, name, id).
    def room_named(rx):
        return next((r for r in all_rooms if re.search(rx, str(r.get("name")), re.I)), None)
    for pose in scene["poses"]:
        for field in ("target", "floor"):
            v = pose.get(field)
            if isinstance(v, str) and v.startswith("room:"):
                r = room_named(v[5:])
                c = _ring_centre(r) if r else None
                if c:
                    targets[v] = (c, r.get("z_level") or 0, 1.1)
                    floors[v] = r.get("z_level") or 0
    stand = hall or ent_room or (all_rooms[0] if all_rooms else None)
    if scene.get("standRoom"):
        stand = room_named(scene["standRoom"]) or stand
    scene.update({"id": sid, "standAt": (stand or {}).get("id"), "hall": (hall or {}).get("name")})
    keep_poses = []
    for pose in scene["poses"]:
        if pose.get("like") in like:
            src = like[pose["like"]]
            pose.update({k: src[k] for k in ("radius", "alpha", "beta")})
        t = pose.get("target")
        if pose.get("hall"):
            t = "hall"
        if isinstance(t, str):
            if t not in targets:
                print(f"[look-bench] keep scene {scene['key']}: no {t!r} here — pose {pose['name']} dropped")
                continue
            (cx, cz), z, lift = targets[t]
            pose["target"] = [round(cx, 3), None, round(cz, 3)]
            pose["targetLevel"] = z
            pose["targetLift"] = pose.get("lift", lift)   # a pose may raise its aim
            if t == "hall":
                pose["hall"] = True
        f = pose.get("floor")
        if isinstance(f, str) and f != "roof":
            if floors.get(f) is None:
                print(f"[look-bench] keep scene {scene['key']}: no {f!r} storey — pose {pose['name']} dropped")
                continue
            pose["floor"] = floors[f]
        keep_poses.append(pose)
    scene["poses"] = keep_poses
    print(f"[look-bench] keep scene {scene['key']}: keep {sid}, grade {grade}, "
          f"hall {(hall or {}).get('name')!r}, walk {(walk or {}).get('name')!r}, court {(court or {}).get('name')!r}")


def _ring(room):
    ring = (room.get("polygon") or [[]])[0]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    return ring


def _dist_to_ring(px, pz, ring):
    """Distance from a point to a closed polygon's boundary."""
    best = float("inf")
    for i in range(len(ring)):
        ax, az = ring[i]
        bx, bz = ring[(i + 1) % len(ring)]
        vx, vz = bx - ax, bz - az
        l2 = vx * vx + vz * vz or 1.0
        t = max(0.0, min(1.0, ((px - ax) * vx + (pz - az) * vz) / l2))
        best = min(best, math.hypot(px - (ax + vx * t), pz - (az + vz * t)))
    return best


def resolve_lot_scene(srv, scene):
    """A house of a town or village (`lot_of`): materialize its first
    enterable lot (by index; `lot_name` picks one by name, a castle's
    "Chapel") and look at it from the interior rig's home."""
    sett = scene["lot_of"]
    layout = srv.get(f"/api/world/settlement/{sett}", timeout=900)["layout"]
    skip = {"wall", "tower", "gate", "well", "garden", "moat"}
    want = scene.get("lot_name")   # e.g. a castle's "Chapel"; else the first house
    if scene.get("lot_index") is not None:
        # one lot by its index in the layout (the town shops' A/B: the same lot before and after), its name checked
        idx = int(scene["lot_index"])
        got = (layout.get("buildings") or [])[idx].get("name")
        if want is not None and got != want:
            raise RuntimeError(f"{scene['key']}: lot {idx} of {sett} is a {got!r}, not a {want!r}")
    else:
        idx = next(i for i, b in enumerate(layout.get("buildings") or [])
                   if b.get("shape") not in skip and "market" not in str(b.get("name")).lower()
                   and (want is None or b.get("name") == want))
    sid = srv.get(f"/api/world/settlement/{sett}/lot/{idx}", timeout=900)["structure_id"]
    scene["id"] = sid
    print(f"[look-bench] {scene['key']}: lot {idx} of {sett} -> {sid}")
    # Rooms by name (as a keep scene's): a pose's "target"/"floor" may be "room:<regex>", and `lookAt: <regex>` (an
    # asset name in that room) turns the camera to stand opposite it across the room's middle, looking at it (a
    # hall shot towards its dais). Ids are minted afresh per run, so resolved here.
    if not any(isinstance(p.get("target"), str) or isinstance(p.get("floor"), str) for p in scene["poses"]):
        return
    b = srv.get(f"/api/world/building/{sid}", timeout=300)
    rooms = sorted(b.get("rooms") or [], key=lambda r: (r.get("z_level") or 0, str(r.get("name")), str(r.get("id"))))
    assets = b.get("asset_points") or []
    bld = b.get("building") or {}
    keep = []
    for pose in scene["poses"]:
        ok = True
        if pose.get("target") == "building":
            # the structure's own centre (its lot's), at grade
            pose["target"] = [round(float(bld.get("local_x") or 0.0), 3), None, round(float(bld.get("local_y") or 0.0), 3)]
            pose["targetLevel"] = 0
            pose["targetLift"] = pose.get("lift", 0.0)
        for field in ("target", "floor"):
            v = pose.get(field)
            if not (isinstance(v, str) and v.startswith("room:")):
                continue
            r = next((r for r in rooms if re.search(v[5:], str(r.get("name")), re.I)), None)
            c = _ring_centre(r) if r else None
            if not c:
                print(f"[look-bench] {scene['key']}: no {v!r} — pose {pose['name']} dropped")
                ok = False
                break
            if field == "floor":
                pose["floor"] = r.get("z_level") or 0
                continue
            pose["target"] = [round(c[0], 3), None, round(c[1], 3)]
            pose["targetLevel"] = r.get("z_level") or 0
            pose["targetLift"] = pose.get("lift", 1.1)
            if pose.get("lookAt"):
                a = next((a for a in sorted(assets, key=lambda a: str(a.get("id")))
                          if a.get("room_id") == r.get("id") and re.search(pose["lookAt"], str(a.get("name")), re.I)),
                         None)
                if a is not None:
                    dx, dz = float(a["local_x"]), float(a["local_y"])
                    pose["alpha"] = math.atan2(c[1] - dz, c[0] - dx)
                    if pose.get("towards"):
                        # the aim a fraction of the way from the middle to the asset
                        f = float(pose["towards"])
                        pose["target"] = [round(c[0] + (dx - c[0]) * f, 3), None, round(c[1] + (dz - c[1]) * f, 3)]
        if ok:
            keep.append(pose)
    scene["poses"] = keep


def camp_cutaway_poses(srv, scene):
    """Poses that put the camp's tall props near the eye ray, derived from
    where they actually stand (the camp's asset points), so a before and an
    after run test the same geometry:

      past_tent        the player, framed with a tent in view off to one side
                       and nowhere near the sight line (the old corridor cut it)
      behind_tent      a low eye behind a tent, looking at the ground just in
                       front of it: the tent genuinely stands in the way
      behind_pavilion  the player seen from behind the lord's pavilion (only
                       when the camp has one)

    and close-ups of the furniture people use and the tents' fronts:
    benches, bench_front, bench_end, tent_door, pavilion_door.
    """
    b = srv.get("/api/world/building/loc_travel_camp", timeout=120)
    pts = b.get("asset_points") or []
    tents = sorted((a for a in pts if a.get("name") == "Tent"),
                   key=lambda a: (float(a["local_x"]), float(a["local_y"])))
    pav = next((a for a in pts if "pavilion" in str(a.get("name")).lower()), None)
    have = {p["name"] for p in scene["poses"]}
    extra = []
    if tents:
        ta = tents[0]
        extra.append({"name": "past_tent", "auto": "player",
                      "aimAt": [float(ta["local_x"]), float(ta["local_y"])],
                      "alphaOffset": 0.5, "radius": 13.0, "beta": 1.12, "alpha": None})
    if len(tents) > 1:
        tb = tents[-1]
        tx, tz = float(tb["local_x"]), float(tb["local_y"])
        # 1.4 m from the tent's centre toward the fire: just off its mouth,
        # close enough that a 1.75 m ridge hides a chest-high focus from an
        # eye at the rig's lowest pitch.
        dx, dz = 50.0 - tx, 50.0 - tz
        n = math.hypot(dx, dz) or 1.0
        fx, fz = tx + dx / n * 1.4, tz + dz / n * 1.4
        extra.append({"name": "behind_tent", "radius": 7.5, "beta": 1.24,
                      "alpha": math.atan2(tz - fz, tx - fx),
                      "target": [round(fx, 3), 1.1, round(fz, 3)]})
    benches = [a for a in pts if "bench" in str(a.get("name")).lower()]
    if benches:
        # The benches from across the fire, close: who sits, and on what.
        bx = sum(float(a["local_x"]) for a in benches) / len(benches)
        bz = sum(float(a["local_y"]) for a in benches) / len(benches)
        extra.append({"name": "benches", "radius": 6.5, "beta": 1.12, "alpha": -HALF_PI,
                      "target": [round(bx, 3), 0.8, round(bz, 3)]})
        # One bench close, from in front and from its end. It faces the fire
        # (ensure_camp's yaw); props face +Z, so its front is (sin, cos) yaw.
        b1 = max(benches, key=lambda a: (float(a["local_x"]), float(a["local_y"])))
        b1x, b1z = float(b1["local_x"]), float(b1["local_y"])
        yaw = math.atan2(50.0 - b1x, 50.0 - b1z)
        extra.append({"name": "bench_front", "radius": 3.6, "beta": 1.2,
                      "alpha": math.atan2(math.cos(yaw), math.sin(yaw)),
                      "target": [round(b1x, 3), 0.6, round(b1z, 3)]})
        extra.append({"name": "bench_end", "radius": 3.6, "beta": 1.2,
                      "alpha": math.atan2(-math.sin(yaw), math.cos(yaw)),
                      "target": [round(b1x, 3), 0.6, round(b1z, 3)]})
    # The tents close, from the fire side: doors, canvas, lines, pegs. The
    # focus stands just outside the door and the eye further toward the
    # fire, so the tent is BEHIND the focus and the cutaway leaves it be.
    def door_pose(name, a, out_m, radius, beta, y, swing):
        ax, az = float(a["local_x"]), float(a["local_y"])
        dx, dz = 50.0 - ax, 50.0 - az
        n = math.hypot(dx, dz) or 1.0
        fx, fz = ax + dx / n * out_m, az + dz / n * out_m
        return {"name": name, "radius": radius, "beta": beta,
                "alpha": math.atan2(dz, dx) + swing, "target": [round(fx, 3), y, round(fz, 3)]}
    if tents:
        extra.append(door_pose("tent_door", tents[0], 1.9, 4.2, 1.15, 0.7, 0.3))
    if pav is not None:
        extra.append(door_pose("pavilion_door", pav, 2.9, 6.0, 1.12, 1.2, -0.25))
        extra.append({"name": "behind_pavilion", "auto": "player",
                      "aimAt": [float(pav["local_x"]), float(pav["local_y"])],
                      "alphaOffset": 0.0, "radius": 12.0, "beta": 1.2, "alpha": None})
    scene["poses"] = scene["poses"] + [p for p in extra if p["name"] not in have]


# ---------------------------------------------------------------------------
# the county and the road (the county-atlas overhaul's A/B poses)
# ---------------------------------------------------------------------------

# Members of a county that are NOT wilderness: they have their own props.
COUNTY_BUILT = ("Settlement", "Village", "Fortification", "Mine", "Traveler's Inn")
COUNTY_LANDMARKS = ("Lighthouse", "Monastery", "Ruin", "Mill")
COAST_LANDMARKS = ("Lighthouse", "Shipwreck", "Cove")
COAST_MEMBERS = ("Coastline",)   # else the shore itself: the member's own centre
COUNTY_CLOSE_ALPHA = -HALF_PI + 0.45


def county_landmark(members, prefer, member_prefer=()):
    """(member, structure or None): the wilderness member that has a structure
    and matches the earliest word of `prefer` (against its type, name and the
    structure's name); else a member whose TYPE is the earliest of
    `member_prefer` (structure or not); else the first member with a
    structure; else the first wilderness member that is not plains. Sorted
    ids, so a rerun picks the same."""
    wild = sorted((m for m in members if m.get("type") not in COUNTY_BUILT and m.get("x") is not None),
                  key=lambda m: m["id"])
    cands = [(m, s) for m in wild for s in sorted(m.get("structures") or [], key=lambda s: s["id"])]
    for word in prefer:
        for m, s in cands:
            if re.search(word, f"{m.get('type')} {m.get('name')} {s.get('name')}", re.I):
                return m, s
    for word in member_prefer:
        for m in wild:
            if re.fullmatch(word, str(m.get("type")), re.I):
                return m, None
    if cands:
        return cands[0]
    pick = next((m for m in wild if m.get("type") != "Plains"), wild[0] if wild else None)
    return pick, None


def county_poses(payload, home_fort=None, town_id=None, prefer=COUNTY_LANDMARKS, coastal=False,
                 member_prefer=()):
    """The county's fixed poses, targets resolved to world (x, y) -> Babylon
    (X, Z) from the /api/world/county payload. Returns (poses, picks).

      wide      the tier's own opening view (rig-home; alpha/beta/radius null
                = whatever the rig opens on, read from the live camera)
      oblique   the same target, 0.45 of the opening radius, swung 0.6 rad
      castle    the county's fortification, close (the home fort if it is here)
      town      its settlement (else a village), close
      landmark  a wilderness member with a structure (`prefer` words first)
      low       a low pose over the county centre, looking toward the castle
      shore     (coastal=True) the harbour town from the land side, looking
                out to sea — the sea lies away from the county's centre"""
    county = payload["county"]
    members = payload.get("members") or []
    forts = sorted((m for m in members if m["type"] == "Fortification"), key=lambda m: m["id"])
    fort = next((m for m in forts if m["id"] == home_fort), forts[0] if forts else None)
    towns = sorted((m for m in members if m["type"] in ("Settlement", "Village")),
                   key=lambda m: (m["type"] != "Settlement", m["id"]))
    town = next((m for m in towns if m["id"] == town_id), towns[0] if towns else None)
    lm, lm_struct = county_landmark(members, prefer, member_prefer)
    ring = (county.get("polygon") or [[]])[0]
    if ring:
        cx = (min(p[0] for p in ring) + max(p[0] for p in ring)) / 2.0
        cz = (min(p[1] for p in ring) + max(p[1] for p in ring)) / 2.0
    else:
        cx, cz = float(county["x"]), float(county["y"])

    def at(name, x, z, radius, alpha, beta, **extra):
        return {"name": name, "target": [round(float(x), 3), None, round(float(z), 3)],
                "radius": radius, "alpha": round(alpha, 4), "beta": beta, **extra}

    poses = [
        {"name": "wide", "auto": "rig-home", "radius": None, "alpha": None, "beta": None},
        {"name": "oblique", "auto": "rig-home", "radius": None, "radiusFrac": 0.45,
         "alpha": round(-HALF_PI + 0.6, 4), "beta": 1.0},
    ]
    picks = {"county": county["id"], "centre": [round(cx, 1), round(cz, 1)]}
    if fort:
        poses.append(at("castle", fort["x"], fort["y"], 28.0, COUNTY_CLOSE_ALPHA, 1.0, focus=fort.get("name")))
        picks["castle"] = {"id": fort["id"], "name": fort.get("name")}
    if town:
        poses.append(at("town", town["x"], town["y"], 30.0, COUNTY_CLOSE_ALPHA, 1.0, focus=town.get("name")))
        picks["town"] = {"id": town["id"], "name": town.get("name"), "type": town["type"]}
    if lm:
        lx, lz = (lm_struct["x"], lm_struct["y"]) if lm_struct else (lm["x"], lm["y"])
        # A wilderness structure's own x, y is the FORT's on this world (every
        # structure of a county stacks on the castle: the county tier draws
        # its lone houses and labels there), which would make `landmark` a
        # second castle shot; the member's own centre is the landmark then.
        if lm_struct and any(math.hypot(lx - m["x"], lz - m["y"]) < 6.0
                             for m in members if m["type"] in COUNTY_BUILT):
            lx, lz = lm["x"], lm["y"]
        focus = (lm_struct or {}).get("name") or lm.get("name")
        poses.append(at("landmark", lx, lz, 22.0, COUNTY_CLOSE_ALPHA, 1.05, focus=focus))
        picks["landmark"] = {"member": lm["id"], "type": lm["type"], "name": lm.get("name"),
                             "structure": (lm_struct or {}).get("name")}
    # Low over the centre, the camera on the far side of it from the castle.
    low_alpha = -HALF_PI + 0.3
    if fort and math.hypot(cx - fort["x"], cz - fort["y"]) > 5.0:
        low_alpha = math.atan2(cz - fort["y"], cx - fort["x"])
    poses.append({"name": "low", "auto": "rig-home", "radius": 60.0, "alpha": round(low_alpha, 4), "beta": 1.25})
    if coastal and town:
        shore_alpha = -HALF_PI
        if math.hypot(cx - town["x"], cz - town["y"]) > 5.0:
            shore_alpha = math.atan2(cz - town["y"], cx - town["x"])
        poses.append(at("shore", town["x"], town["y"], 70.0, shore_alpha, 1.08, focus=town.get("name")))
    return poses, picks


def home_county(srv, locs, contains):
    """(county id, home fort id): the county that holds the player's seat — the
    one the HUD's location chain names, else the parent of the home fort, else
    the county nearest the home fort."""
    hud = srv.get("/api/player/hud")
    home = (hud.get("home") or {}).get("id")
    county = ((hud.get("location") or {}).get("nav") or {}).get("county")
    counties = {loc["id"]: loc for loc in locs if loc.get("type") == "County"}
    if county in counties:
        return county, home
    for a, b in contains:
        if b == home and a in counties:
            return a, home
    fort = next((loc for loc in locs if loc["id"] == home), None)
    if fort and counties:
        near = min(counties.values(), key=lambda c: ((c["x"] - fort["x"]) ** 2 + (c["y"] - fort["y"]) ** 2, c["id"]))
        return near["id"], home
    return None, home


def coastal_county(locs, contains, not_this):
    """(county id, harbour town id): the first county (by its harbour town's
    id, Settlements before Villages) that has a coastal town, other than
    `not_this` unless it is the only one. The /api/world/overworld rows carry
    `coastal` on every Settlement and Village (the Atlas moors a harbour)."""
    counties = {loc["id"] for loc in locs if loc.get("type") == "County"}
    parent = {}
    for a, b in contains:
        if a in counties:
            parent.setdefault(b, a)
    towns = sorted((loc for loc in locs if loc.get("coastal") and loc.get("type") in ("Settlement", "Village")),
                   key=lambda loc: (loc["type"] != "Settlement", loc["id"]))
    towns = [t for t in towns if t["id"] in parent]
    pick = next((t for t in towns if parent[t["id"]] != not_this), towns[0] if towns else None)
    return (parent[pick["id"]], pick["id"]) if pick else (None, None)


def road_scene(info):
    """The road tier's scene, from look_bench_states' staging of a riding column
    (info["road"]: where it stands, which way it faces). Every pose aims at the
    rig's own target — the lead rider — so the poses differ only in the camera:

      follow    the rig's opening pose (what the player gets on entering)
      close     a three-quarter look at the head of the column from AHEAD of it
      high      the whole column and the road from above and behind
      side      the column side-on, low
      crossing  the river the column is riding up to, from the column's side
                (only when the staging found a crossing on the road)

    The camera sits at target + radius * (cos alpha, sin alpha) in (X, Z), so
    "behind" is the heading reversed. The numbers are pinned in scenes.json."""
    road = info.get("road") or {}
    hx, hz = road.get("heading") or [0.0, 1.0]
    behind = math.atan2(-hz, -hx)
    ahead = math.atan2(hz, hx)
    poses = [
        {"name": "follow", "auto": "rig-home", "radius": None, "alpha": None, "beta": None},
        {"name": "close", "auto": "rig-home", "radius": 16.0, "alpha": round(ahead + 0.7, 4), "beta": 1.15},
        {"name": "high", "auto": "rig-home", "radius": 90.0, "alpha": round(behind + 0.35, 4), "beta": 0.75},
        {"name": "side", "auto": "rig-home", "radius": 24.0, "alpha": round(behind + 1.2, 4), "beta": 1.2},
    ]
    if road.get("river_at"):
        # The river the column is riding up to (the staging parks it a short
        # way short of a crossing): how the road meets the water.
        rx, rz = road["river_at"]
        poses.append({"name": "crossing", "target": [rx, None, rz], "radius": 34.0,
                      "alpha": round(behind + 0.4, 4), "beta": 1.0})
    return {"key": "road", "label": f"The road: the column riding to {info.get('target_name') or info.get('target')}",
            "tier": "road", "id": None, "standAt": None, "staged": "road",
            "road": road, "to": info.get("target"), "poses": poses}


def inn_scenes(info, wanted):
    """The Living Inn's three rooms, from look_bench_states' "inn" staging (a
    county inn on a performer night, the clock inside the set, the lord stood
    in the taproom and the evening's patrons seated). The inn and its rooms
    are minted by the staging (ensure_poi_structures), so these are always
    chosen afresh, pinned or not.

      inn_taproom  wide and oblique from the interior rig's home, and
                   `performer`: close on the performer's own body
                   (auto 'mesh:', the wisp core), with the room roster
                   written beside the shots (dumpRoom)
      inn_chamber  a guest chamber ("The ... Chamber"), wide and oblique
      inn_yard     the Yard & Stables, wide and oblique
      inn_cellar   the Cellar & Storeroom (the night-light check: it has no
                   household to light it), wide, oblique and about the lord"""
    wide = {"name": "wide", "auto": "rig-home", "radius": None, "alpha": -HALF_PI, "beta": 0.92}
    obl = {"name": "oblique", "auto": "rig-home", "radius": 8.0, "alpha": -HALF_PI + 0.6, "beta": 1.15}
    out = []
    perf = info.get("room_performer") or info.get("performer") or {}
    if "inn_taproom" in wanted:
        poses = [dict(wide), dict(obl)]
        if perf.get("cid"):
            core = f"mesh:wisp:live:{perf['cid']}:core"
            # `front`: the camera before the performer as they face (the
            # client turns a seated body to its stool's facing).
            poses.append({"name": "performer", "auto": core, "front": 0.35,
                          "radius": 4.6, "alpha": None, "beta": 1.1, "lift": 0.7})
            poses.append({"name": "performer_side", "auto": core, "front": 1.2,
                          "radius": 3.2, "alpha": None, "beta": 1.2, "lift": 0.8})
            # The other three instruments on the same body (the client's
            # bench hook __sovereignPerform), then the server's own again.
            for inst in ("fiddle", "pipe", "tabor"):
                poses.append({"name": f"performer_{inst}", "auto": core, "front": 0.3, "radius": 2.8,
                              "alpha": None, "beta": 1.2, "lift": 0.8,
                              "before": f"window.__sovereignPerform?.('{inst}')"})
            poses.append({"name": "performer_close", "auto": core, "front": 0.3, "radius": 2.8,
                          "alpha": None, "beta": 1.2, "lift": 0.8,
                          "before": "window.__sovereignPerform?.(null)"})
            # The room turned to the music: the listeners from behind the performer.
            poses.append({"name": "listeners", "auto": core, "front": 3.14159,
                          "radius": 6.0, "alpha": None, "beta": 1.0, "lift": 0.6})
        # Right-click on the counter: the wheel's "Take a room…"; then the
        # picker itself (the client's bench hook __sovereignRoomPicker).
        poses.append({"name": "counter_wheel", "auto": "station:service bar", "radius": 5.0,
                      "alpha": -HALF_PI + 0.4, "beta": 1.0, "hover": "station:service bar",
                      "rightClick": True, "showUi": True})
        poses.append({"name": "room_picker", "auto": "station:service bar", "radius": 5.0,
                      "alpha": -HALF_PI + 0.4, "beta": 1.0, "showUi": True,
                      "before": "window.__sovereignRoomPicker?.()"})
        # Book the picked bed (the cheapest he can afford): the panel closes,
        # the receipt rides the feed, and the picker re-opened shows it his.
        poses.append({"name": "room_booked", "auto": "station:service bar", "radius": 5.0,
                      "alpha": -HALF_PI + 0.4, "beta": 1.0, "showUi": True,
                      "before": "document.querySelector('.room-booking .rb-book')?.click(); "
                                "await new Promise((r) => setTimeout(r, 2500)); "
                                "window.__sovereignRoomPicker?.(); "
                                "await new Promise((r) => setTimeout(r, 1500));"})
        out.append({"key": "inn_taproom", "tier": "interior", "id": info["inn"],
                    "standAt": info["taproom"], "staged": "inn", "dumpRoom": True,
                    "label": f"The taproom of an inn on a performer night ({perf.get('instrument')})",
                    "performer": perf, "poses": poses})
    for key, rid, label in (("inn_chamber", info.get("chamber"), f"A guest chamber ({info.get('chamber_name')})"),
                            ("inn_yard", info.get("yard"), "The inn's Yard & Stables"),
                            ("inn_cellar", info.get("cellar"), "The inn's Cellar & Storeroom")):
        if key not in wanted:
            continue
        if not rid:
            print(f"[look-bench] {key}: the staged inn has no such room — scene dropped")
            continue
        out.append({"key": key, "tier": "interior", "id": info["inn"], "standAt": rid,
                    "staged": "inn", "label": label, "dumpRoom": True,
                    "poses": [dict(wide), dict(obl),
                              # close on the room itself (rig-home is the
                              # building's middle): the player stands in it
                              {"name": "here", "auto": "mesh:wisp:player:core", "lift": 0.8,
                               "radius": 6.5, "alpha": -HALF_PI + 0.5, "beta": 0.95}]})
    return out


def wild_scenes(srv, wanted):
    """Open Country's scenes for the biomes in `wanted` (WILD_SCENES keys),
    from what stage_wild minted (WILD_INFO). Each is the open-air scene of one
    wilderness point, entered as an interior and shot like the camp: wide and
    oblique from the rig's home, `here` close on the player, and `water` where
    the scene has any — the camera standing on the clearing's far side, looking
    toward it. The bearing is read off the building payload's `scene`
    (water_bearing, degrees clockwise from map north; the interior's frame has
    north at -z and east at +x, so the water lies toward (sin b, -cos b) and the
    camera, which sits at (cos alpha, sin alpha) from its target, stands on the
    opposite side: alpha = atan2(cos b, -sin b)). Returns (scenes, notes)."""
    wide = {"name": "wide", "auto": "rig-home", "radius": None, "alpha": -HALF_PI, "beta": 0.92}
    obl = {"name": "oblique", "auto": "rig-home", "radius": 8.0, "alpha": -HALF_PI + 0.6, "beta": 1.15}
    out, notes = [], {}
    for key, biome in WILD_SCENES.items():
        if key not in wanted:
            continue
        info = WILD_INFO.get(key) or {}
        if not info.get("scene"):
            why = info.get("missing") or "the staging did not mint it"
            notes[f"{key}_missing"] = why
            print(f"[look-bench] {key}: {why} — scene dropped")
            continue
        poses = [dict(wide), dict(obl),
                 {"name": "here", "auto": "mesh:wisp:player:core", "lift": 0.8,
                  "radius": 6.5, "alpha": -HALF_PI + 0.5, "beta": 0.95}]
        scene = {}
        try:
            scene = (srv.get(f"/api/world/building/{info['scene']}", timeout=300) or {}).get("scene") or {}
        except Exception as exc:    # the payload is the proof the scene stands: say so
            notes[f"{key}_payload"] = f"the building payload failed: {exc}"
            print(f"[look-bench] {key}: building payload failed: {exc}")
        bearing = scene.get("water_bearing")
        if isinstance(bearing, (int, float)):
            b = math.radians(float(bearing))
            poses.append({"name": "water", "auto": "rig-home", "radius": 22.0,
                          "alpha": round(math.atan2(math.cos(b), -math.sin(b)), 4), "beta": 1.0})
        # THE FLOOR'S RIGHT-CLICK (phase 6): a drag-free right click on the open
        # ground a few metres off the lord (hoverOffset: the interior's x, z from the
        # rig's target, so it never lands on his own body) opens the context menu,
        # and the wild's rows - Forage, Fish, Walk, Sit by the water, each with its
        # minutes - ride the shot and its JSON (`menu`).
        poses.append({"name": "floor_menu", "auto": "rig-home", "radius": None,
                      "alpha": -HALF_PI, "beta": 0.92, "hover": "floor",
                      "hoverOffset": [4.0, 3.0], "rightClick": True, "showUi": True})
        out.append({"key": key, "label": f"Open country: {biome} ({info.get('name')})",
                    "tier": "interior", "id": info["scene"], "name": info.get("name"),
                    "standAt": info.get("room") or info["scene"], "wild": scene or None,
                    "poses": poses})
    return out, notes


def landmark_scenes(srv, wanted):
    """Open Country's purpose-built landmarks for the keys in `wanted`
    (LANDMARK_SCENES), from what stage_landmark found (LANDMARK_INFO). Each is a
    building entered as an interior, the lord in its entrance room: `wide` from the
    rig's home, `here` close on the player, then one pose PER PIECE named in the table,
    aimed at that asset's own coordinates (the first of its name by id), the camera on
    the side it faces (its yaw: a prop faces +Z, forward is (sin yaw, cos yaw), and the
    camera stands at (cos alpha, sin alpha) from its target), on its own storey (`floor`
    names it, `targetLevel`/`targetLift` set the height) — so a lamp room on the top
    floor is shot from the lamp room. Returns (scenes, notes)."""
    wide = {"name": "wide", "auto": "rig-home", "radius": None, "alpha": -HALF_PI, "beta": 0.92}
    here = {"name": "here", "auto": "mesh:wisp:player:core", "lift": 0.8,
            "radius": 6.5, "alpha": -HALF_PI + 0.5, "beta": 0.95}
    out, notes = [], {}
    for key, (kind, targets) in LANDMARK_SCENES.items():
        if key not in wanted:
            continue
        info = LANDMARK_INFO.get(key) or {}
        if not info.get("id"):
            why = info.get("missing") or "the staging did not find it"
            notes[f"{key}_missing"] = why
            print(f"[look-bench] {key}: {why} — scene dropped")
            continue
        try:
            payload = srv.get(f"/api/world/building/{info['id']}", timeout=600) or {}
        except Exception as exc:
            notes[f"{key}_payload"] = f"the building payload failed: {exc}"
            print(f"[look-bench] {key}: building payload failed: {exc} — scene dropped")
            continue
        rooms = payload.get("rooms") or []
        ents = payload.get("entrances") or []
        stand = (ents[0].get("room") if ents else None) or (rooms[0]["id"] if rooms else info["id"])
        assets = sorted(payload.get("asset_points") or [], key=lambda a: str(a.get("id")))
        poses = [dict(wide), dict(here)]
        seen = {}
        for name, lift, dist, beta in targets:
            a = next((x for x in assets if x.get("name") == name), None)
            slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            if a is None:
                notes[f"{key}_{slug}_missing"] = f"no '{name}' in the payload's asset points"
                print(f"[look-bench] {key}: no '{name}' among the {len(assets)} asset points")
                continue
            z = a.get("z_level") or 0
            yaw = a.get("yaw")
            alpha = (round(math.atan2(math.cos(yaw), math.sin(yaw)), 4)
                     if isinstance(yaw, (int, float)) else round(-HALF_PI + 0.5, 4))
            seen[name] = {"at": [a.get("local_x"), a.get("local_y")], "z_level": z, "yaw": yaw}
            poses.append({"name": slug, "target": [float(a["local_x"]), None, float(a["local_y"])],
                          "floor": z, "targetLevel": z, "targetLift": lift,
                          "radius": dist, "alpha": alpha, "beta": beta})
        notes[f"{key}_pieces"] = seen
        out.append({"key": key,
                    "label": f"Open country landmark: {kind} ({info.get('name')})"
                             + (" [relabelled]" if info.get("relabelled") else ""),
                    "tier": "interior", "id": info["id"], "name": info.get("name"),
                    "standAt": stand, "poses": poses})
    return out, notes


def _polyline_points(pts, step=2.0):
    """Points every `step` metres along a polyline [[x, z], ...]."""
    out = []
    for i in range(len(pts) - 1):
        (ax, az), (bx, bz) = pts[i], pts[i + 1]
        n = max(1, int(math.hypot(bx - ax, bz - az) / step))
        for k in range(n):
            t = k / n
            out.append((ax + (bx - ax) * t, az + (bz - az) * t))
    if pts:
        out.append((pts[-1][0], pts[-1][1]))
    return out


def _wild_heights(srv, terrain):
    """The wild host's heightmap as a sampler h(x, z) (nearest sample, metres), or None.
    Read off the running server (/api/world/terrain/wild/<host>/heightmap: float32, row-major, rows +z)."""
    import array
    import urllib.request
    url = (terrain or {}).get("url")
    side = int((terrain or {}).get("side") or 0)
    cell = float((terrain or {}).get("cell") or 1.0)
    origin = (terrain or {}).get("origin") or None
    if not url or side <= 0 or not origin:
        return None
    try:
        with urllib.request.urlopen(srv.base_url + url, timeout=120) as resp:
            raw = resp.read()
    except Exception as exc:
        print(f"[look-bench] heightmap read failed ({exc}); poses keep their angles")
        return None
    data = array.array("f")
    data.frombytes(raw[: side * side * 4])
    if len(data) < side * side:
        return None
    ox, oz = float(origin[0]), float(origin[1])

    def h(x, z):
        i = min(side - 1, max(0, int(round((x - ox) / cell))))
        j = min(side - 1, max(0, int(round((z - oz) / cell))))
        return float(data[j * side + i])
    return h


def _clear_pose(h, tgt_xz, radius, alpha, beta, eye=1.6, clear=1.2):
    """(radius, alpha, beta) of an ArcRotate pose whose camera AND the line from it to the target
    stand clear of the terrain (S1 leftover: the cove's approach camera stood inside the cliff).
    The camera is at target + r (cos a sin b, cos b, sin a sin b), the target at the ground + `eye`.
    Tries the asked pose, then turns round the target, then lifts, then draws in. None if h is None."""
    if h is None:
        return None
    tx, tz = tgt_xz
    ty = h(tx, tz) + eye

    def ok(r, a, b):
        for k in range(1, 41):
            t = k / 40.0
            x = tx + r * t * math.cos(a) * math.sin(b)
            z = tz + r * t * math.sin(a) * math.sin(b)
            y = ty + r * t * math.cos(b)
            if t > 0.12 and y < h(x, z) + clear:
                return False
        return True
    if ok(radius, alpha, beta):
        return radius, alpha, beta
    for b in (beta, 1.3, 1.18, 1.05, 0.92):
        for k in range(1, 13):
            for sd in (1, -1):
                a = alpha + sd * k * 0.26
                if ok(radius, a, b):
                    return radius, round(a, 4), b
        for r in (radius * 0.75, radius * 0.55):
            if ok(r, alpha, b):
                return round(r, 2), alpha, b
    return radius, alpha, 0.8


def place_scenes(srv, wanted, census=False):
    """Open Country on real terrain for the keys in `wanted` (PLACE_SCENES), from
    what stage_place staged (PLACE_INFO). Poses are derived from the host's
    `wild_layout` (the frame is the interior's: x east, z south, alpha measured as
    ArcRotateCamera's, the camera at target + r(cos a, ., sin a)):
    the landmark's door (or the layout's centre) is the subject; the approach is
    the road/path point nearest 38 m from it; the cliff pose stands over the
    cliff line nearest the door, looking down past it at the sea. When `census`
    is True, only the `approach` pose is kept (one arrival shot per place).
    Returns (scenes, notes)."""
    out, notes = [], {}
    for key, kind in PLACE_SCENES.items():
        if key not in wanted:
            continue
        info = PLACE_INFO.get(key) or {}
        host = info.get("host")
        if not host:
            why = info.get("missing") or "the staging did not stage it"
            notes[f"{key}_missing"] = why
            print(f"[look-bench] {key}: {why} — scene dropped")
            continue
        try:
            payload = srv.get(f"/api/world/building/{host}", timeout=900) or {}
        except Exception as exc:
            notes[f"{key}_payload"] = f"the building payload failed: {exc}"
            print(f"[look-bench] {key}: building payload failed: {exc} — scene dropped")
            continue
        layout = payload.get("wild_layout") or {}
        terrain = payload.get("terrain") or {}
        if not layout or not terrain:
            notes[f"{key}_not_wild"] = "the payload carries no terrain/wild_layout"
            print(f"[look-bench] {key}: payload has no terrain/wild_layout (server piece missing?)")
        cx, cz = (layout.get("center") or [0.0, 0.0])[:2]
        lm = layout.get("landmark") or None
        door = tuple((lm or {}).get("door") or (cx, cz))
        # The approach: the road or path point nearest 38 m from the door.
        ways = [w.get("pts") or [] for w in (layout.get("paths") or [])] + \
               [w.get("pts") or [] for w in (layout.get("roads") or [])]
        best, best_d = None, 1e9
        for pts in ways:
            for (x, z) in _polyline_points(pts):
                d = abs(math.hypot(x - door[0], z - door[1]) - 38.0)
                if d < best_d:
                    best, best_d = (x, z), d
        app = best or (door[0], door[1] + 38.0)
        a_app = round(math.atan2(app[1] - door[1], app[0] - door[0]), 4)
        r_app = round(max(20.0, min(60.0, math.hypot(app[0] - door[0], app[1] - door[1]))), 2)
        tgt = [float(door[0]), None, float(door[1])]
        # The approach must stand OUTSIDE the ground: on a cliff path (the cove's switchback)
        # the road point 38 m off lies up the cliff, and the camera stood inside the rock.
        b_app = 1.42
        cleared = _clear_pose(_wild_heights(srv, terrain), (door[0], door[1]), r_app, a_app, b_app)
        if cleared and cleared != (r_app, a_app, b_app):
            notes[f"{key}_approach_cleared"] = {"was": [r_app, a_app, b_app], "now": list(cleared)}
            print(f"[look-bench] {key}: the approach stood in the ground; moved to r {cleared[0]} a {cleared[1]} b {cleared[2]}")
            r_app, a_app, b_app = cleared
        poses = [
            {"name": "wide", "target": tgt, "radius": 120.0, "alpha": round(a_app + 0.55, 4), "beta": 0.95},
            {"name": "approach", "target": tgt, "radius": r_app, "alpha": a_app, "beta": b_app},
            {"name": "here", "auto": "mesh:wisp:player:core", "lift": 0.8,
             "radius": 7.0, "alpha": round(a_app + 0.9, 4), "beta": 1.08},
            {"name": "slope", "auto": "mesh:wisp:player:core", "lift": 0.4,
             "radius": 12.0, "alpha": round(a_app + 2.2, 4), "beta": 1.4},
        ]
        cliff = layout.get("cliff") or None
        if cliff and len(cliff) >= 2:
            pts = _polyline_points(cliff, 4.0)
            cx0, cz0 = min(pts, key=lambda q: math.hypot(q[0] - door[0], q[1] - door[1]))
            # Seaward: away from the door, 25 m out past the edge.
            vx, vz = cx0 - door[0], cz0 - door[1]
            vl = math.hypot(vx, vz) or 1.0
            sea = (cx0 + vx / vl * 25.0, cz0 + vz / vl * 25.0)
            # The camera stands on the cliff top to one side of the landmark (a
            # turn off the line through the door, or it stands inside the
            # tower), high over the edge, looking down at the sea's foot.
            poses.append({"name": "cliff", "target": [round(sea[0], 2), None, round(sea[1], 2)],
                          "radius": 110.0, "alpha": round(math.atan2(-vz, -vx) + 0.8, 4), "beta": 0.55})
        poses.append({"name": "floor_menu", "auto": "mesh:wisp:player:core", "lift": 0.0,
                      "radius": 16.0, "alpha": round(a_app + 0.9, 4), "beta": 0.95,
                      "hover": "floor", "hoverOffset": [3.5, 2.5], "rightClick": True, "showUi": True})
        # The walk: from where the lord stands to a point 14 m short of the door
        # on the approach, the first soul there at his heels.
        wx = door[0] + (app[0] - door[0]) * (14.0 / max(14.0, math.hypot(app[0] - door[0], app[1] - door[1])))
        wz = door[1] + (app[1] - door[1]) * (14.0 / max(14.0, math.hypot(app[0] - door[0], app[1] - door[1])))
        poses.append({"name": "walk", "target": [round(wx, 2), None, round(wz, 2)], "radius": 16.0,
                      "alpha": round(a_app + 1.1, 4), "beta": 1.15,
                      "before": f"await window.__sovereignWild?.benchWalk({wx:.2f}, {wz:.2f});"})
        if lm:
            rooms = payload.get("rooms") or []
            wild_room = info.get("wild_room")
            inner = next((r for r in sorted(rooms, key=lambda r: str(r.get("id")))
                          if r.get("id") != wild_room and (r.get("z_level") or 0) == 0
                          and r.get("polygon")), None)
            # `polygon` is a list of rings (the first is the outline).
            poly = (inner or {}).get("polygon") or []
            ring = poly[0] if poly and isinstance(poly[0], list) and poly[0] and isinstance(poly[0][0], list) else poly
            if ring:
                ix = sum(float(q[0]) for q in ring) / len(ring)
                iz = sum(float(q[1]) for q in ring) / len(ring)
                poses.append({"name": "inside", "target": [round(ix, 2), None, round(iz, 2)],
                              "radius": 10.0, "alpha": round(a_app + 0.6, 4), "beta": 0.95,
                              "before": "window.__sovereignWild?.placePlayerInside();"})
            else:
                notes[f"{key}_inside"] = "no room under the landmark's roof in the payload"
        if census:
            poses = [p for p in poses if p["name"] == "approach"]
        for extra in EXTRA_PLACE_POSES:
            like = next((p for p in poses if p["name"] == extra.get("like")), None)
            if extra.get("like") and like is None:
                notes[f"{key}_extra_{extra.get('name')}"] = f"no pose named {extra.get('like')} to copy"
                continue
            pose = {**(like or {}), **{k: v for k, v in extra.items() if k != "like"}}
            poses.append(pose)
        bname = (payload.get("building") or {}).get("name") or info.get("name")
        out.append({"key": key, "label": f"Open country on terrain: {kind} ({bname})",
                    "tier": "interior", "id": host, "name": info.get("name") or bname,
                    "standAt": info.get("wild_room") or host, "dumpRoom": True, "poses": poses})
        notes[f"{key}_layout"] = {"center": [cx, cz], "door": list(door), "approach": list(app),
                                  "heart": layout.get("heart"), "sea_level": layout.get("sea_level"),
                                  "roads": len(layout.get("roads") or []), "paths": len(layout.get("paths") or []),
                                  "cliff": bool(cliff), "terrain": terrain}
    return out, notes


def select_scenes(srv, world, wanted, max_scan, census=False):
    """Deterministic picks (sorted ids). Returns (scenes, prefetch, notes)."""
    ow = srv.get("/api/world/overworld", timeout=300)
    locs = ow.get("locations") or []
    by_type = {}
    for loc in locs:
        by_type.setdefault(loc.get("type"), []).append(loc)
    for v in by_type.values():
        v.sort(key=lambda loc: loc["id"])
    notes = {"location_types": {k: len(v) for k, v in sorted(by_type.items(), key=lambda kv: str(kv[0]))}}
    scenes = []
    prefetch = []

    if "overworld_home" in wanted:
        scenes.append({
            "key": "overworld_home", "label": "Overworld over the player's home county",
            "tier": "overworld", "id": None, "standAt": None,
            "poses": OVERWORLD_POSES,
        })

    picks = {}
    if {"grounds_hall_tower", "grounds_quadrangle", "keep_hall", "keep_desk"} & set(wanted):
        seen = []
        first_court = None
        for fort in by_type.get("Fortification", [])[:max_scan]:
            if "hall_tower" in picks and "quadrangle" in picks:
                break
            t0 = time.time()
            srv.get(f"/api/world/settlement/{fort['id']}", timeout=900)
            prefetch.append(fort["id"])
            arch, courts = plan_archetype(world, fort["id"])
            seen.append(f"{fort['id']} {arch} ({time.time() - t0:.1f}s)")
            print(f"[look-bench]   fort {fort['id']} {fort.get('name')!r}: {arch}")
            if arch == "hall_tower":
                picks.setdefault("hall_tower", (fort, arch))
            if arch in ("courtyard_house", "quadrangle"):
                picks.setdefault("quadrangle", (fort, arch))
            if courts and first_court is None:
                first_court = (fort, arch)
        if "quadrangle" not in picks and first_court is not None:
            picks["quadrangle"] = first_court   # the nearest thing: a plan with a court
        notes["forts_scanned"] = seen
    for key, pick_key, label in (("grounds_hall_tower", "hall_tower", "Castle grounds, hall-and-tower keep"),
                                 ("grounds_quadrangle", "quadrangle", "Castle grounds, quadrangle keep")):
        if key not in wanted:
            continue
        if pick_key not in picks:
            notes[f"{key}_missing"] = "no fort with that plan within --max-scan"
            continue
        fort, arch = picks[pick_key]
        payload = srv.get(f"/api/world/settlement/{fort['id']}", timeout=900)
        scenes.append({"key": key, "label": f"{label} ({arch})", "tier": "settlement",
                       "id": fort["id"], "name": fort.get("name"), "archetype": arch,
                       "standAt": fort["id"], "poses": settlement_poses(payload, "grounds")})

    for key, types, label in (("town", ("Settlement", "Town", "City"), "Town"),
                              ("village", ("Village",), "Village")):
        if key not in wanted:
            continue
        cands = sorted((loc for t in types for loc in by_type.get(t, [])), key=lambda loc: loc["id"])
        if not cands:
            notes[f"{key}_missing"] = f"no location of type {types}"
            continue
        loc = cands[0]
        payload = srv.get(f"/api/world/settlement/{loc['id']}", timeout=900)
        scenes.append({"key": key, "label": f"{label}: {loc.get('name')}", "tier": "settlement",
                       "id": loc["id"], "name": loc.get("name"), "type": loc.get("type"),
                       "standAt": loc["id"], "poses": settlement_poses(payload, key)})

    if "keep_hall" in wanted:
        if "hall_tower" in picks:
            scenes.append(keep_hall_scene(picks["hall_tower"][0]["id"]))
        else:
            notes["keep_hall_missing"] = "no hall_tower fort within --max-scan"
    if "keep_desk" in wanted and "hall_tower" in picks:
        scenes.append(keep_desk_scene(picks["hall_tower"][0]["id"]))

    if "camp" in wanted:
        scenes.append({
            "key": "camp", "label": "The roadside camp", "tier": "interior",
            "id": "loc_travel_camp", "name": "Roadside Camp", "standAt": "loc_travel_camp_room",
            "poses": [{"name": "wide", "auto": "rig-home", "radius": None,
                       "alpha": -HALF_PI, "beta": 0.92},
                      {"name": "oblique", "auto": "rig-home", "radius": 8.0,
                       "alpha": -HALF_PI + 0.6, "beta": 1.15}],
        })
    if WILD_SCENES.keys() & set(wanted):
        wild, wild_notes = wild_scenes(srv, wanted)
        scenes += wild
        notes.update(wild_notes)
    if LANDMARK_SCENES.keys() & set(wanted):
        lm, lm_notes = landmark_scenes(srv, wanted)
        scenes += lm
        notes.update(lm_notes)
    if PLACE_SCENES.keys() & set(wanted):
        pl, pl_notes = place_scenes(srv, wanted, census=census)
        scenes += pl
        notes.update(pl_notes)
    if {"county", "county_coast"} & set(wanted):
        contains = ow.get("contains") or []
        home_id, home_fort = home_county(srv, locs, contains)
        notes["home_county"] = home_id
        if "county" in wanted:
            if home_id:
                payload = srv.get(f"/api/world/county/{home_id}", timeout=300)
                poses, picks = county_poses(payload, home_fort=home_fort)
                name = payload["county"].get("name")
                scenes.append({"key": "county", "label": f"County of {name}, the player's home",
                               "tier": "county", "id": home_id, "name": name, "standAt": None,
                               "picks": picks, "poses": poses})
            else:
                notes["county_missing"] = "the player's home county could not be resolved"
        if "county_coast" in wanted:
            coast_id, town_id = coastal_county(locs, contains, home_id)
            if coast_id:
                payload = srv.get(f"/api/world/county/{coast_id}", timeout=300)
                poses, picks = county_poses(payload, town_id=town_id, prefer=COAST_LANDMARKS, coastal=True,
                                            member_prefer=COAST_MEMBERS)
                name = payload["county"].get("name")
                scenes.append({"key": "county_coast", "label": f"County of {name}, a coastal county",
                               "tier": "county", "id": coast_id, "name": name, "standAt": None,
                               "picks": picks, "poses": poses})
            else:
                notes["county_coast_missing"] = "no county holds a Settlement or Village with coastal: true"
    order = {k: i for i, k in enumerate((*SCENE_ORDER, *PLACE_SCENES))}
    scenes.sort(key=lambda s: order.get(s["key"], 99))
    return scenes, prefetch, notes


# ---------------------------------------------------------------------------

def parse_args():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default=None,
                    help="output subfolder under game/test/out/look-bench (default: a timestamp)")
    ap.add_argument("--out", default=None, help="output directory (overrides --label)")
    ap.add_argument("--world", default=None, help="world id under MAIN/backend/worlds")
    ap.add_argument("--world-db", default=None, help="path to a world.kuzu")
    ap.add_argument("--scenes", default=None, help="pin to this scenes.json (ids + poses)")
    ap.add_argument("--fresh", action="store_true", help="select scenes anew even if a baseline exists")
    ap.add_argument("--only", default=None, help=f"comma list of scene keys: {','.join(SCENE_ORDER)}")
    ap.add_argument("--place", default=None, metavar="KEY[,KEY...]",
                    help="stage and shoot any wilderness biome or landmark kind via "
                         "db/wild_stage.stage_place; case-insensitive, slug form accepted "
                         "(e.g. hunters-cabin == \"Hunter's Cabin\")")
    ap.add_argument("--census", action="store_true",
                    help="stage and shoot every wilderness biome and landmark kind present in "
                         "the world (db/wild_stage.census), one pose per place (approach), "
                         "and write census.json")
    ap.add_argument("--ab", action="store_true",
                    help="with Open Country's place_* scenes: also shoot the settlement tier's "
                         "town and village in the same run, at the same hour (the A/B)")
    # Render options default to None: a pinned run takes the pinned file's
    # options unless one is given here, so an "after" set is shot exactly as
    # its baseline was. RENDER_DEFAULTS applies when neither says.
    ap.add_argument("--gfx", default=None, choices=("low", "medium", "high"),
                    help="renderer tier (?gfx=); the game's 'auto' resolves to medium (default medium)")
    ap.add_argument("--size", default=None, help="viewport WxH (default 1920x1080)")
    ap.add_argument("--engine", default=None, choices=("webgl2", "auto"),
                    help="webgl2 forces ?gl=1 (default); auto takes WebGPU as the game does")
    ap.add_argument("--swiftshader", action="store_true", default=None,
                    help="software WebGL2 instead of the GPU (ANGLE D3D11)")
    ap.add_argument("--show-ui", action="store_true", default=None,
                    help="keep the DOM HUD in the shots")
    ap.add_argument("--daynight", action="store_true", default=None,
                    help="let the world clock light the scene (default: settings.dayNight off = noon)")
    ap.add_argument("--no-presence", action="store_true", default=None,
                    help="do not stand the player in each place (spyglass view, no street life)")
    ap.add_argument("--no-weather", action="store_true", default=None,
                    help="settings.weather off: a clear sky, whatever the world's weather is "
                         "(a look at the stone rather than the mist)")
    ap.add_argument("--camp-party", default=None,
                    help="comma list of character ids to seat in the camp with the lord "
                         "(/api/dev/place into its room once he stands there)")
    ap.add_argument("--hour", type=int, default=None, choices=range(24), metavar="0..23",
                    help="set the world copy's clock to this hour before boot (e.g. 22 for "
                         "the night camp: bedrolls laid, the night dress latched)")
    ap.add_argument("--date", default=None, metavar="YYYY-MM-DD",
                    help="set the world copy's calendar day before boot (a January date plus "
                         "--query 'sky=snow&skyStrength=0.9' shoots the open country under snow)")
    ap.add_argument("--settle-ms", type=int, default=4000, help="extra wait after a scene is ready")
    ap.add_argument("--pose-settle-ms", type=int, default=2500, help="wait after setting the camera")
    ap.add_argument("--max-scan", type=int, default=80, help="forts to scan for the castle archetypes")
    ap.add_argument("--backend-port", type=int, default=8010)
    ap.add_argument("--vite-port", type=int, default=5174)
    ap.add_argument("--keep-work", action="store_true", help="keep the world copy after the run")
    ap.add_argument("--reuse-work", action="store_true",
                    help="reuse the world copy a previous --keep-work run left in the scratch "
                         "(its castles are already generated, so a look-dev loop skips the "
                         "prefetch cost); implies --keep-work")
    ap.add_argument("--world-caches", action="store_true",
                    help="copy the world's own cached castle plans and grounds layouts "
                         "(assets/tier3/*_plan.json, *_layout.json) into the copy, so its forts "
                         "are drawn as the player sees them rather than re-solved by this code; "
                         "with --reuse-work they are copied over the kept copy's again")
    ap.add_argument("--query", default="",
                    help="extra page query, k=v&k=v (a look-dev hatch such as season=summer)")
    ap.add_argument("--dress", default=None, choices=("night", "dawn"),
                    help="latch the scene's atmosphere to a dress before shooting (a look at the "
                         "lit windows, say), whatever hour the world copy holds")
    ap.add_argument("--pick-check", action="store_true",
                    help="on settlement scenes, list the pickable meshes and fire the right-click "
                         "menu's unfiltered scene.pick at projected building centres; the tally "
                         "goes into each shot's json and the log")
    ap.add_argument("--select-only", action="store_true",
                    help="boot, choose scenes, write scenes.json, stop (no browser)")
    ap.add_argument("--node", default="node", help="node executable")
    ap.add_argument("--eval", default=None,
                    help="a JS expression file evaluated in the page after every shot; "
                         "its result is written beside the PNG as <shot>.eval.json")
    ap.add_argument("--script", default=None,
                    help="with --state: a .mjs module exporting run(ctx) that drives the staged world "
                         "instead of the built-in recipe (ui_shots.mjs)")
    ap.add_argument("--extra-poses", default=None, metavar="FILE",
                    help="a JSON list of poses appended to every --place scene; a pose may copy "
                         "another's camera with 'like': 'inside' and override fields (name, "
                         "floor, before, beta...) - two shots of one pose seconds apart show motion")
    ap.add_argument("--add-poses", action="store_true",
                    help="on a pinned run, append the poses this code defines that the pinned "
                         "file lacks (by name) to each scene it knows — e.g. the overworld's "
                         "close and hover poses on a baseline shot before they existed")
    ap.add_argument("--state", default=None,
                    help="shoot game STATES instead of scenes: comma list of "
                         "muster,wait-turning,riding,halt,camp,hud-home,hud-panel,parley-open,"
                         "prompt,atlas-route,county-card,controls,moot,journal_deeds,"
                         "dossier_deeds,moot_deeds,court,moot_morning (implies --show-ui)")
    ap.add_argument("--intro", action="store_true",
                    help="photograph the new-game chronicle on a copy of the tutoria template "
                         "(intro_NN.png slow walk, then a fast-click pass; intro.json)")
    ap.add_argument("--wide-sizes", default="2560x1080,3440x1440",
                    help="extra viewports for the overworld state shots ('' for none)")
    ap.add_argument("--max-pulses", type=int, default=24,
                    help="idle pulses the muster state may send (5.2 s apart)")
    # The z-fight instruments (game/tools/look_bench_zfight.mjs).
    ap.add_argument("--zfight", action="store_true",
                    help="run the flicker detector on every pose (a heat map + json beside each "
                         "shot) and the static coplanar-overlap scan on every scene; implies "
                         "--no-presence --no-weather and noon (no --daynight)")
    ap.add_argument("--zfight-mode", default="depth", choices=("depth", "orbit"),
                    help="depth: jitter only the projection's depth mapping (image-stable, the "
                         "default); orbit: nudge the camera a sub-milliradian, as play does")
    ap.add_argument("--zfight-frames", type=int, default=10, help="jittered frames per pose")
    ap.add_argument("--zfight-plant", action="store_true",
                    help="plant panel pairs at gaps 0/1mm/5mm/2cm/10cm before each capture "
                         "(the detector's own validation)")
    ap.add_argument("--zfight-no-static", action="store_true", help="skip the static scan")
    ap.add_argument("--bodies", action="store_true",
                    help="keep 3D baked bodies active under no_llm (sets SOVEREIGN_BODIES=1)")
    return ap.parse_args()


RENDER_DEFAULTS = {"gfx": "medium", "size": [1920, 1080], "engine": "webgl2", "gpu": True,
                   "show_ui": False, "daynight": False, "presence": True, "weather": True,
                   "hour": None, "bodies": False}


def render_options(args, pinned_opts):
    """Explicit flag > the pinned scenes.json's options > RENDER_DEFAULTS."""
    opts = {**RENDER_DEFAULTS, **{k: v for k, v in (pinned_opts or {}).items()
                                  if k in RENDER_DEFAULTS}}
    if args.gfx is not None:
        opts["gfx"] = args.gfx
    if args.size is not None:
        try:
            opts["size"] = [int(v) for v in args.size.lower().split("x")]
        except ValueError:
            sys.exit("--size must look like 1920x1080")
    if args.engine is not None:
        opts["engine"] = args.engine
    if args.swiftshader is not None:
        opts["gpu"] = not args.swiftshader
    if args.show_ui is not None:
        opts["show_ui"] = args.show_ui
    if args.daynight is not None:
        opts["daynight"] = args.daynight
    if args.no_presence is not None:
        opts["presence"] = not args.no_presence
    if args.no_weather is not None:
        opts["weather"] = not args.no_weather
    if args.hour is not None:
        opts["hour"] = args.hour
    if getattr(args, "bodies", False):
        opts["bodies"] = True
    if getattr(args, "zfight", False):
        # Freeze everything that moves: no people, no weather, the noon light.
        opts.update(presence=False, weather=False, daynight=False)
    return opts


def main():
    # Line-buffered, so our lines interleave with the node driver's in order.
    sys.stdout.reconfigure(line_buffering=True)
    args = parse_args()
    if args.extra_poses:
        with open(args.extra_poses, encoding="utf-8") as fh:
            EXTRA_PLACE_POSES[:] = list(json.load(fh))
    for port in (args.backend_port, args.vite_port):
        if port in LIVE_PORTS:
            sys.exit(f"[look-bench] port {port} belongs to the live game; refusing")
        if _port_busy(port):
            sys.exit(f"[look-bench] port {port} is already in use; free it or pass another port")

    rp = _load("run_probes")
    try:
        sh = _load("scenario_harness")
    except ImportError as exc:
        sys.exit(f"[look-bench] {exc} — run this with the MAIN checkout's "
                 "backend/.venv/Scripts/python.exe")
    _here, main_checkout, python_exe, worlds_dir = rp.locate_main_and_paths()
    python_exe = sh.find_venv_python(BACKEND)
    main_game = os.path.join(main_checkout, "game")

    label = args.label or datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = os.path.abspath(args.out) if args.out else os.path.join(OUT_ROOT, label)
    if (os.path.isdir(out_dir) and os.path.normcase(out_dir) != os.path.normcase(OUT_ROOT)
            and os.path.commonpath([out_dir, OUT_ROOT]) == OUT_ROOT):
        shutil.rmtree(out_dir)   # a label's folder is always a fresh set
    os.makedirs(out_dir, exist_ok=True)

    place_wanted = []
    if args.place or args.census:
        ws = _load("wild_stage")
        if args.place:
            for raw in args.place.split(","):
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    canon = ws.resolve_key(raw)
                except ValueError as exc:
                    sys.exit(f"[look-bench] {exc}")
                skey = ws.scene_key(canon)
                PLACE_SCENES[skey] = canon
                WILD_STAGE_KEYS[skey] = canon
                if skey not in place_wanted:
                    place_wanted.append(skey)
        if args.census:
            for canon in ws.ALL_KEYS:
                skey = ws.scene_key(canon)
                PLACE_SCENES[skey] = canon
                WILD_STAGE_KEYS[skey] = canon
                if not args.place and skey not in place_wanted:
                    place_wanted.append(skey)

    pinned = None
    baseline_scenes = os.path.join(OUT_ROOT, "baseline", "scenes.json")
    if args.state or args.place or args.census:
        if args.scenes:
            pinned = os.path.abspath(args.scenes)
    elif args.scenes:
        pinned = os.path.abspath(args.scenes)
    elif (not args.fresh and os.path.exists(baseline_scenes)
          and os.path.normcase(os.path.dirname(baseline_scenes)) != os.path.normcase(out_dir)):
        pinned = baseline_scenes
    pinned_data = None
    if pinned:
        with open(pinned, "r", encoding="utf-8") as f:
            pinned_data = json.load(f)
        print(f"[look-bench] scenes pinned to {pinned}")
    if args.state and args.show_ui is None:
        args.show_ui = True     # a state is a UI check
    opts = render_options(args, (pinned_data or {}).get("options"))

    # A pinned file may name scenes of its own (any key); --only picks among
    # them. Unpinned, the keys are the bench's own selection. The optional
    # scenes (keep_hall) run only when --only names them, pinned or not.
    known = ([s["key"] for s in pinned_data["scenes"]] if pinned_data else list(SCENE_ORDER))
    if args.only:
        wanted = [k.strip() for k in args.only.split(",") if k.strip()]
        for k in place_wanted:
            if k not in wanted:
                wanted.append(k)
    elif place_wanted:
        wanted = list(place_wanted)
    else:
        wanted = [k for k in known if k not in OPTIONAL_SCENES]
    if "wild" in wanted:     # --only wild: every biome's open-air scene
        wanted = [k for k in wanted if k != "wild"] + [k for k in WILD_SCENES if k not in wanted]
    if "landmark" in wanted:     # --only landmark: every purpose-built landmark's rooms
        wanted = [k for k in wanted if k != "landmark"] + [k for k in LANDMARK_SCENES if k not in wanted]
    if "place" in wanted:     # --only place: every Open Country place on real terrain
        wanted = [k for k in wanted if k != "place"] + [k for k in PLACE_SCENES if k not in wanted]
    if args.ab and any(k in PLACE_SCENES for k in wanted):
        # The A/B: the settlement tier's town and village beside the places.
        wanted += [k for k in ("town", "village") if k not in wanted]
    unknown = [k for k in wanted if k not in known and k not in SCENE_ORDER and k not in PLACE_SCENES]
    if unknown:
        sys.exit(f"[look-bench] unknown scene keys {unknown}; known: {', '.join(known)}")

    if args.intro:
        args.show_ui = True
        src_db = args.world_db or os.path.join(main_checkout, "backend", "tutorials", "tutoria", "world.kuzu")
        world_label = "tutoria"
    elif pinned_data and not args.world and not args.world_db:
        src_db = pinned_data.get("world", {}).get("src_db")
        world_label = pinned_data.get("world", {}).get("id")
        if not src_db or not os.path.exists(src_db):
            src_db, world_label = rp.select_world_db(DB_DIR, main_checkout, worlds_dir)
    else:
        src_db, world_label = rp.select_world_db(DB_DIR, main_checkout, worlds_dir,
                                                 args.world, args.world_db)

    work_env = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    work = (os.path.join(work_env, "look_bench") if work_env
            else os.path.join(DB_DIR, "look_bench_tmp"))
    os.makedirs(work, exist_ok=True)
    print(f"[look-bench] checkout {CHECKOUT}")
    print(f"[look-bench] world {world_label} ({src_db}); scratch {work}")
    if args.intro:
        return run_intro(args, rp, sh, main_checkout, main_game, python_exe, src_db, work, out_dir, opts)
    if args.state:
        return run_states(args, rp, sh, main_checkout, main_game, python_exe, src_db,
                          world_label, work, out_dir, opts)
    t_start = time.time()
    # The scenes that need the world staged first (the road: a journey riding)
    # are shot in passes of their own, each on a fresh world copy and boot;
    # every other scene shares the first pass. scenes.json and perf.md carry
    # all the passes.
    plain = [k for k in wanted if k not in STAGED_SCENES]
    staged = [k for k in wanted if k in STAGED_SCENES]
    carry = {"scenes": [], "shots": [], "errors": []}
    exit_code = 0
    shared = (args, rp, sh, main_checkout, main_game, python_exe, src_db, world_label,
              work, out_dir, opts, pinned, pinned_data)
    if plain:
        exit_code = run_scene_pass(*shared, plain, None, carry, t_start)
    # One pass per staged key — except a SHARED staging (the inn's rooms),
    # whose keys are shot together on one copy and one boot.
    passes = []
    for key in staged:
        kind = STAGED_SCENES[key]
        grp = next((p for p in passes if kind in SHARED_STAGINGS and p[1] == kind), None)
        if grp:
            grp[0].append(key)
        else:
            passes.append(([key], kind))
    for keys, kind in passes:
        exit_code = run_scene_pass(*shared, keys, kind, carry, t_start) or exit_code
    print(f"[look-bench] done in {time.time() - t_start:.0f} s -> {out_dir}")
    return exit_code


def run_scene_pass(args, rp, sh, main_checkout, main_game, python_exe, src_db, world_label,
                   work, out_dir, opts, pinned, pinned_data, wanted, staging, carry, t_start):
    """One world copy, one backend boot and one browser run over the scenes in
    `wanted`. `staging` (a look_bench_states kind, None for the plain pass)
    puts the world in a state BEFORE the boot — the road scene's riding
    column. `carry` holds the scenes, shots and errors of the passes already
    run, so the scenes.json and perf.md written here cover them all."""
    if args.reuse_work:
        args.keep_work = True
    kept = os.path.join(work, "world")
    if args.reuse_work and staging is None and os.path.exists(os.path.join(kept, "world.kuzu")):
        world, how = kept, "reused the kept world copy (--reuse-work)"
        if args.world_caches:
            n = copy_world_caches(src_db, world)
            how += f"; {n} cached plans/layouts from the world copied over it (--world-caches)"
    else:
        world, how = stage_world(rp, main_checkout, python_exe, src_db, work,
                                 world_caches=args.world_caches,
                                 name="world" if staging is None else f"world_{staging}")
    print(f"[look-bench] world copy: {how}")

    exit_code = 0
    try:
        lbs = staged_info = None
        if staging:
            lbs = _load_tool("look_bench_states")
            staged_info = lbs.run_stage_subprocess(python_exe, staging, world)
            print(f"[look-bench] staged {staging}: {json.dumps(staged_info, default=str)[:500]}")
        if "camp" in wanted or opts["hour"] is not None or args.date:
            stage_camp(python_exe, world, camp="camp" in wanted, hour=opts["hour"], date=args.date)
        # Open Country: the scenes the world has not been walked into yet.
        wild_keys = [k for k in wanted if k in WILD_SCENES]
        if wild_keys:
            stage_wild(python_exe, world, wild_keys)
            print(f"[look-bench] staged wild: {json.dumps(WILD_INFO, default=str)[:600]}")
        landmark_keys = [k for k in wanted if k in LANDMARK_SCENES]
        if landmark_keys:
            stage_landmark(python_exe, world, landmark_keys)
            print(f"[look-bench] staged landmarks: {json.dumps(LANDMARK_INFO, default=str)[:900]}")
        place_keys = [k for k in wanted if k in PLACE_SCENES]
        if place_keys or args.census:
            stage_place(python_exe, world, place_keys, census=bool(args.census))
            print(f"[look-bench] staged places: {json.dumps(PLACE_INFO, default=str)[:900]}")
        extra_env = {"SOVEREIGN_ACCOST_P": "0", "SOVEREIGN_INTRO_DONE": "1",
                     "SOVEREIGN_PROMPT_LOG_DIR": world}
        if opts.get("bodies"):
            extra_env["SOVEREIGN_BODIES"] = "1"
        if staging:
            extra_env.update(lbs.DEAD_PROXY_ENV)
        server = sh.ScenarioServer(BACKEND, world, port=args.backend_port, probe=False,
                                   no_llm=True, extra_env=extra_env)
        # /api/quit folds the WAL in before it exits, and after a run that
        # generated a dozen castles that can take longer than the harness's
        # 20 s default; its fallback, terminate(), ends only the venv launcher
        # shim and orphans the real interpreter. Give the clean exit time.
        server.shutdown = functools.partial(server.shutdown, timeout_s=120.0)
        with server as srv:
            print(f"[look-bench] backend up on :{args.backend_port} "
                  f"({time.time() - t_start:.0f} s so far)")
            info = lbs.prepare(staging, srv, staged_info) if staging else None
            if pinned_data:
                prefetch = [] if staging else list(pinned_data.get("prefetch") or [])
                for fid in prefetch:
                    srv.get(f"/api/world/settlement/{fid}", timeout=900)
                scenes = [s for s in pinned_data["scenes"] if s["key"] in wanted]
                if args.add_poses:
                    extra = {"overworld_home": OVERWORLD_POSES}
                    for s in scenes:
                        have = {p["name"] for p in s["poses"]}
                        s["poses"] = s["poses"] + [dict(p) for p in extra.get(s["key"], [])
                                                   if p["name"] not in have]
                for s in scenes:
                    if s["tier"] == "settlement":
                        payload = srv.get(f"/api/world/settlement/{s['id']}", timeout=900)
                        # A pinned scene may leave its poses to the bench: none,
                        # or a list of pose NAMES (settlement_poses).
                        if not s.get("poses") or all(isinstance(p, str) for p in s["poses"]):
                            lay = payload.get("layout") or {}
                            kind = ("grounds" if lay.get("kind") == "castle_grounds"
                                    else "village" if (payload.get("settlement") or {}).get("type") == "Village"
                                    else "town")
                            s["poses"] = settlement_poses(payload, kind, tuple(s.get("poses") or ("wide", "oblique")))
                notes = {"pinned_from": pinned}
                # A baseline shot before keep_hall existed still names the
                # hall-and-tower fort its grounds were taken from.
                if "keep_hall" in wanted and not any(s["key"] == "keep_hall" for s in scenes):
                    ht = next((s for s in pinned_data["scenes"] if s["key"] == "grounds_hall_tower"), None)
                    if ht is not None:
                        scenes.append(keep_hall_scene(ht["id"]))
                    else:
                        notes["keep_hall_missing"] = "the pinned file has no grounds_hall_tower fort"
                # A baseline shot before the county or the road existed names
                # neither: choose them afresh (the same deterministic picks).
                have = {s["key"] for s in scenes}
                if staging and "road" in wanted and "road" not in have:
                    scenes.append(road_scene(info))
                    notes["road_selected_fresh"] = True
                if any(k in WILD_SCENES for k in wanted):
                    # The wild scenes are minted by stage_wild on THIS copy: always afresh.
                    wild, wild_notes = wild_scenes(srv, wanted)
                    scenes = [s for s in scenes if s["key"] not in WILD_SCENES] + wild
                    notes.update(wild_notes)
                    notes["wild_selected_fresh"] = True
                if any(k in LANDMARK_SCENES for k in wanted):
                    # The landmarks are found (or relabelled) by stage_landmark on THIS copy.
                    lm, lm_notes = landmark_scenes(srv, wanted)
                    scenes = [s for s in scenes if s["key"] not in LANDMARK_SCENES] + lm
                    notes.update(lm_notes)
                    notes["landmark_selected_fresh"] = True
                if any(k in PLACE_SCENES for k in wanted):
                    # The places are staged by stage_place on THIS copy: always afresh.
                    pl, pl_notes = place_scenes(srv, wanted, census=bool(args.census))
                    scenes = [s for s in scenes if s["key"] not in PLACE_SCENES] + pl
                    notes.update(pl_notes)
                    notes["place_selected_fresh"] = True
                if staging == "inn":
                    # The inn and its rooms are minted by the staging: always afresh.
                    scenes = [s for s in scenes if STAGED_SCENES.get(s["key"]) != "inn"] + inn_scenes(info, wanted)
                    notes["inn_selected_fresh"] = True
                fresh = [k for k in wanted if k in ("county", "county_coast") and k not in have]
                if fresh:
                    more, _pf, more_notes = select_scenes(srv, world, fresh, args.max_scan,
                                                          census=bool(args.census))
                    scenes += more
                    notes["selected_fresh"] = {**more_notes, "keys": fresh}
                order = {k: i for i, k in enumerate((*SCENE_ORDER, *PLACE_SCENES))}
                scenes.sort(key=lambda s: order.get(s["key"], 99))
            elif staging == "inn":
                scenes, prefetch, notes = inn_scenes(info, wanted), [], {"staged": info}
            elif staging:
                scenes, prefetch, notes = [road_scene(info)], [], {"staged": info}
            else:
                scenes, prefetch, notes = select_scenes(srv, world, wanted, args.max_scan,
                                                        census=bool(args.census))
            for s in scenes:
                if s.get("keep_of"):
                    resolve_keep_hall(srv, s)
                if s.get("lot_of"):
                    resolve_lot_scene(srv, s)
                if s["key"] == "camp":
                    camp_cutaway_poses(srv, s)
                    if args.camp_party:
                        s["party"] = [c.strip() for c in args.camp_party.split(",") if c.strip()]

            meta = {
                "world": {"id": world_label, "src_db": src_db, "copy": how},
                "checkout": CHECKOUT,
                "git_head": _git("rev-parse", "HEAD"),
                "git_dirty": bool(_git("status", "--porcelain", "--untracked-files=no")),
                "created": datetime.datetime.now().isoformat(timespec="seconds"),
                "options": opts,
            }
            scenes_doc = {**meta, "prefetch": prefetch, "notes": notes,
                          "scenes": carry["scenes"] + scenes}
            with open(os.path.join(out_dir, "scenes.json"), "w", encoding="utf-8") as f:
                json.dump(scenes_doc, f, indent=2)
            if args.select_only:
                if args.census:
                    write_census(out_dir, meta, carry["shots"], notes, carry["errors"])
                print(f"[look-bench] --select-only: {os.path.join(out_dir, 'scenes.json')}")
                return 0

            job = _driver_job(args, main_game, out_dir, work, opts)
            job["scenes"] = scenes
            if staging:
                job["logTag"] = staging
            job["evalFile"] = os.path.abspath(args.eval) if args.eval else None
            job["pickCheck"] = bool(args.pick_check)
            job["dress"] = args.dress
            if args.zfight:
                job["zfight"] = {"mode": args.zfight_mode, "frames": args.zfight_frames,
                                 "plant": bool(args.zfight_plant), "static": not args.zfight_no_static}
            exit_code, results = run_driver(args.node, job, work)
            # scenes.json again, with every 'auto' pose resolved to numbers.
            resolved = {r["key"]: r.get("poses") for r in results.get("scenes", [])}
            for s in scenes:
                if resolved.get(s["key"]):
                    s["poses"] = [{k: v for k, v in p.items() if k != "auto"}
                                  for p in resolved[s["key"]]]
            carry["scenes"] += scenes
            carry["shots"] += results.get("shots", [])
            carry["errors"] += results.get("errors", [])
            scenes_doc["scenes"] = carry["scenes"]
            scenes_doc["errors"] = carry["errors"]
            with open(os.path.join(out_dir, "scenes.json"), "w", encoding="utf-8") as f:
                json.dump(scenes_doc, f, indent=2)
            write_perf(out_dir, meta, carry["shots"])
            if args.census:
                write_census(out_dir, meta, carry["shots"], notes, carry["errors"])
    finally:
        log_src = os.path.join(world, "backend.log")
        if os.path.exists(log_src):
            shutil.copyfile(log_src, os.path.join(
                out_dir, "backend.log" if staging is None else f"backend-{staging}.log"))
        _kill_listener(args.backend_port, "the bench backend")
        _kill_listener(args.vite_port, "the bench vite")
        if not args.keep_work:
            shutil.rmtree(world, ignore_errors=True)
    return exit_code


def run_driver(node, job, work):
    """Write the job, run look_bench.mjs on it, return (exit_code, results)."""
    job_path = os.path.join(work, "job.json")
    results_path = job["resultsPath"]
    if os.path.exists(results_path):
        os.remove(results_path)
    with open(job_path, "w", encoding="utf-8") as f:
        json.dump(job, f, indent=2)
    proc = subprocess.Popen([node, DRIVER, job_path], cwd=GAME)
    try:
        exit_code = proc.wait(timeout=60 * 60)
    except subprocess.TimeoutExpired:
        print("[look-bench] the browser driver timed out; killing it")
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        exit_code = 1
    finally:
        if proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True)
    results = {}
    if os.path.exists(results_path):
        with open(results_path, "r", encoding="utf-8") as f:
            results = json.load(f)
    return exit_code, results


def _driver_job(args, main_game, out_dir, work, opts):
    """The fields every look_bench.mjs job carries (scenes and states alike)."""
    width, height = opts["size"]
    return {
        "mainGame": main_game, "wtGame": GAME,
        "backendUrl": f"http://127.0.0.1:{args.backend_port}",
        "vitePort": args.vite_port, "viteCacheDir": os.path.join(work, "vite_cache"),
        "outDir": out_dir, "resultsPath": os.path.join(work, "results.json"),
        "gfx": opts["gfx"], "engine": opts["engine"], "width": width, "height": height,
        "swiftshader": not opts["gpu"], "showUi": opts["show_ui"],
        "presence": opts["presence"],
        "settleMs": args.settle_ms, "poseSettleMs": args.pose_settle_ms,
        # sovereign:settings as the page will read them. dayNight off lights
        # every shot at noon (atmosphere.resolve), whatever hour the world
        # copy was saved at.
        "settings": {"graphics": opts["gfx"], "dayNight": bool(opts["daynight"]),
                     "shadows": True, "weather": bool(opts.get("weather", True)), "ambientEffects": True,
                     "perfHud": False, "uiScale": 1, "edgePan": False,
                     "cinematicCamera": True, "brightness": 1},
        "scenes": [],
        "query": getattr(args, "query", "") or "",
    }


def _parse_sizes(text):
    sizes = []
    for part in (text or "").split(","):
        part = part.strip().lower()
        if not part:
            continue
        try:
            w, h = (int(v) for v in part.split("x"))
        except ValueError:
            sys.exit(f"--wide-sizes: {part!r} must look like 2560x1080")
        sizes.append([w, h])
    return sizes


def run_states(args, rp, sh, main_checkout, main_game, python_exe, src_db, world_label,
               work, out_dir, opts):
    """--state: one fresh world copy and one boot per staging (look_bench_states
    decides which states share one), the browser driver's state recipes on it,
    and states.json. Returns the exit code."""
    lbs = _load_tool("look_bench_states")
    states = [s.strip() for s in args.state.split(",") if s.strip()]
    unknown = [s for s in states if s not in lbs.STATES]
    if unknown or not states:
        sys.exit(f"[look-bench] unknown states {unknown}; known: {', '.join(lbs.STATES)}")
    wide = _parse_sizes(args.wide_sizes)
    t_start = time.time()
    summary = {
        "world": {"id": world_label, "src_db": src_db},
        "checkout": CHECKOUT,
        "git_head": _git("rev-parse", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain", "--untracked-files=no")),
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
        "options": opts, "states": states, "stagings": [],
    }
    exit_code = 0
    for staging, group in lbs.stagings_for(states):
        rec = {"staging": staging, "states": group}
        print(f"[look-bench] === staging {staging}: {', '.join(group)} ===")
        world, how = stage_world(rp, main_checkout, python_exe, src_db, work,
                                 world_caches=args.world_caches)
        rec["copy"] = how
        try:
            staged = lbs.run_stage_subprocess(python_exe, staging, world)
            rec["staged"] = staged
            print(f"[look-bench] staged {staging}: {json.dumps(staged, default=str)[:400]}")
            extra_env = {"SOVEREIGN_ACCOST_P": "0", "SOVEREIGN_INTRO_DONE": "1",
                         "SOVEREIGN_PROMPT_LOG_DIR": world, **lbs.DEAD_PROXY_ENV}
            if opts.get("bodies"):
                extra_env["SOVEREIGN_BODIES"] = "1"
            server = sh.ScenarioServer(BACKEND, world, port=args.backend_port, probe=False,
                                       no_llm=True, extra_env=extra_env)
            server.shutdown = functools.partial(server.shutdown, timeout_s=120.0)
            with server as srv:
                print(f"[look-bench] backend up on :{args.backend_port} "
                      f"({time.time() - t_start:.0f} s so far)")
                info = lbs.prepare(staging, srv, staged)
                rec["prepared"] = info
                job = _driver_job(args, main_game, out_dir, work, opts)
                job["stateRun"] = {"staging": staging, "states": group, "info": info,
                                   "maxPulses": args.max_pulses, "wideSizes": wide,
                                   "script": os.path.abspath(args.script) if args.script else None}
                code, results = run_driver(args.node, job, work)
                rec["driver_exit"] = code
                rec["results"] = results
                exit_code = exit_code or code
        except Exception as exc:
            import traceback
            traceback.print_exc()
            rec["error"] = f"{type(exc).__name__}: {exc}"
            exit_code = 1
        finally:
            log_src = os.path.join(world, "backend.log")
            if os.path.exists(log_src):
                shutil.copyfile(log_src, os.path.join(out_dir, f"backend-{staging}.log"))
            _kill_listener(args.backend_port, "the bench backend")
            _kill_listener(args.vite_port, "the bench vite")
            if not args.keep_work:
                shutil.rmtree(world, ignore_errors=True)
        summary["stagings"].append(rec)
        with open(os.path.join(out_dir, "states.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2, default=str)
    shots = [s for r in summary["stagings"] for s in (r.get("results") or {}).get("shots", [])]
    errors = [e for r in summary["stagings"] for e in (r.get("results") or {}).get("errors", [])]
    errors += [f"{r['staging']}: {r['error']}" for r in summary["stagings"] if r.get("error")]
    for s in shots:
        print(f"[look-bench]   {os.path.basename(s['png'])}")
    for e in errors:
        print(f"[look-bench] ERROR {e}")
    print(f"[look-bench] states done in {time.time() - t_start:.0f} s -> {out_dir}")
    return exit_code


def run_intro(args, rp, sh, main_checkout, main_game, python_exe, src_db, work, out_dir, opts):
    """--intro: a COPY of the tutorial template inside a throwaway registry (so the world's
    `intro_pending` marker and the active pointer are real, as after Tutorials > Start), the
    backend on it, and the browser driver's runIntro. Returns the exit code."""
    lbs = _load_tool("look_bench_states")
    t_start = time.time()
    registry = os.path.join(work, "registry")
    shutil.rmtree(registry, ignore_errors=True)
    world, how = stage_world(rp, main_checkout, python_exe, src_db, work, name=os.path.join("registry", "intro-world"))
    with open(os.path.join(registry, "active_world.json"), "w", encoding="utf-8") as f:
        json.dump({"world_id": "intro-world"}, f)
    open(os.path.join(world, "intro_pending"), "w").close()
    print(f"[look-bench] intro world {world} ({how})")
    exit_code = 0
    try:
        extra_env = {"SOVEREIGN_ACCOST_P": "0", "SOVEREIGN_WORLDS_DIR": registry,
                     "SOVEREIGN_PROMPT_LOG_DIR": world, **lbs.DEAD_PROXY_ENV}
        if opts.get("bodies"):
            extra_env["SOVEREIGN_BODIES"] = "1"
        server = sh.ScenarioServer(BACKEND, world, port=args.backend_port, probe=False,
                                   no_llm=True, extra_env=extra_env)
        server.shutdown = functools.partial(server.shutdown, timeout_s=120.0)
        with server:
            print(f"[look-bench] backend up on :{args.backend_port} ({time.time() - t_start:.0f} s so far)")
            job = _driver_job(args, main_game, out_dir, work, opts)
            job["introRun"] = {"world": "intro-world"}
            exit_code, results = run_driver(args.node, job, work)
            for e in results.get("errors", []):
                print(f"[look-bench] ERROR {e}")
    finally:
        log_src = os.path.join(world, "backend.log")
        if os.path.exists(log_src):
            shutil.copyfile(log_src, os.path.join(out_dir, "backend-intro.log"))
        _kill_listener(args.backend_port, "the bench backend")
        _kill_listener(args.vite_port, "the bench vite")
        if not args.keep_work:
            shutil.rmtree(registry, ignore_errors=True)
    print(f"[look-bench] intro done in {time.time() - t_start:.0f} s -> {out_dir}")
    return exit_code


def _load_tool(name):
    """Import game/tools/<name>.py (this checkout) by path."""
    spec = importlib.util.spec_from_file_location(f"look_bench_tool_{name}",
                                                  os.path.join(HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# fps is left out of the table on purpose: the render loop is capped at 60
# (SceneManager FRAME_MS), so it reads 60 for anything this GPU can draw.
# render ms (renderCost in the driver) is the frame-cost number to compare.
PERF_COLS = (("drawCalls", "draw"), ("triangles", "tris"), ("activeMeshes", "active"),
             ("totalMeshes", "meshes"), ("activeVerticesDrawn", "verts drawn"),
             ("textureVramMB", "tex MB"), ("gpuVramMB", "gpu MB"), ("renderMsAvg", "render ms"))


def write_perf(out_dir, meta, shots):
    rows = [{"shot": f"{s['scene']}__{s['pose']}", "id": s.get("id"), "presence": s.get("presence"),
             "converged": (s.get("camera") or {}).get("converged"),
             **{k: s["stats"].get(k) for k, _ in PERF_COLS},
             "ready_ms": s.get("readyMs"), "goto_ms": s.get("gotoMs"),
             "build_ms": s.get("buildMs"), "vram": s.get("vram"), "vram_tex": s.get("vramTexMB"),
             "vram_buf": s.get("vramBufMB"), "vram_top": s.get("vramTop"),
             "fps": s["stats"].get("fps"), "engine": s["stats"].get("engine"),
             "renderer": s["stats"].get("renderer")} for s in shots]
    with open(os.path.join(out_dir, "perf.json"), "w", encoding="utf-8") as f:
        json.dump({**meta, "shots": rows}, f, indent=2)
    lines = ["| shot | " + " | ".join(h for _, h in PERF_COLS) + " | goto ms | ready ms | build ms | vram MB |",
             "|---|" + "---:|" * (len(PERF_COLS) + 4)]
    for r in rows:
        lines.append(f"| {r['shot']} | " + " | ".join(str(r[k]) for k, _ in PERF_COLS)
                     + f" | {r['goto_ms']} | {r['ready_ms']} | {r['build_ms']} | {r['vram']} |")
    renderer = next((r["renderer"] for r in rows if r.get("renderer")), "?")
    engine = next((r["engine"] for r in rows if r.get("engine")), "?")
    lines.append("")
    lines.append(f"{engine} on {renderer}; gfx {meta['options']['gfx']}; "
                 f"{meta['options']['size'][0]}x{meta['options']['size'][1]}; "
                 f"code {meta['git_head'][:10]}{' (dirty)' if meta['git_dirty'] else ''}")
    with open(os.path.join(out_dir, "perf.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


def write_census(out_dir, meta, shots, notes, errors):
    """Write `<out_dir>/census.json`: `{places: [{key, mode, host_id, name, png, note}], missing: [...]}`."""
    ws = _load("wild_stage")
    shot_by_scene = {s.get("scene"): s for s in (shots or []) if s.get("scene")}
    places = []
    missing = []
    for row in CENSUS_INFO.get("rows") or []:
        canon = row["key"]
        mode = row["mode"]
        if not row.get("present"):
            missing.append(canon)
            continue
        skey = ws.scene_key(canon)
        if skey not in PLACE_SCENES:
            continue
        pinfo = PLACE_INFO.get(skey) or {}
        host_id = pinfo.get("host")
        name = row.get("name") or pinfo.get("name") or pinfo.get("building_name")
        shot = shot_by_scene.get(skey)
        expected_png = f"{skey}__approach.png"
        if shot and shot.get("png"):
            png = os.path.basename(shot["png"])
        elif os.path.exists(os.path.join(out_dir, expected_png)):
            png = expected_png
        else:
            png = None
        note_parts = [pinfo.get("note") or pinfo.get("missing") or ""]
        if notes.get(f"{skey}_payload"):
            note_parts.append(str(notes[f"{skey}_payload"]))
        if notes.get(f"{skey}_not_wild"):
            note_parts.append(str(notes[f"{skey}_not_wild"]))
        for err in (errors or []):
            if str(err).startswith(f"{skey}:"):
                note_parts.append(str(err))
        places.append({
            "key": canon,
            "mode": mode,
            "host_id": host_id,
            "name": name,
            "png": png,
            "note": "; ".join(p for p in note_parts if p),
        })
    doc = {
        **meta,
        "places": places,
        "missing": missing,
    }
    out_path = os.path.join(out_dir, "census.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
    print(f"[look-bench] census.json -> {out_path} "
          f"({len(places)} present, {len(missing)} missing: {', '.join(missing) or 'none'})")


if __name__ == "__main__":
    sys.exit(main())
