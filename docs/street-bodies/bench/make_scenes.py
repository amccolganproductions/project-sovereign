"""Write the look-bench scenes file for the street-bodies stills.

    <MAIN>/backend/.venv/Scripts/python.exe docs/street-bodies/bench/make_scenes.py <out.json> [pose,pose...]
    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --scenes <out.json> \\
        --backend-port 8071 --vite-port 5201 --out <shots dir>

World: the probe testbed (blackwatergard-392a3f), as docs/bind-rigs/bench. The
lord (Count Ketil) and his wife (Fiona) are staged in his solar (the open
floor between the map table and the door) and at the roadside camp. Each
pose's `before` stands the wife on a fixed spot (window.__sovereignBinds.stage
with no hold), then hands the tier ONE parley turn carrying only her `pose`
(window.__sovereignBinds.turnPose — the tier's own animateTurnMove), exactly
the pose a structured act on the ground/floor station or a bare kneel sends.
The camera is held on her spot every frame, so a before and an after shot
share one camera. Anyone else in the room is sent to the chapel first, pinned.
"""
import json
import math
import sys

FORT = "loc_b1ab6a96-0802-4caa-8a2f-e04e534fedb1"     # Cinderfall Keep
WIFE = "e108899f-0700-40de-a8e2-99c4920118a6"         # Fiona of Cinderfall
CHAPEL = "loc_d16cce51-dee5-47ac-8dd7-0feca9155f30"   # where the rest of the room is sent
HP = math.pi / 2

LIB = r"""
const WIFE = '%s';
const CHAPEL = '%s';
const B = window.__sovereignBinds;
const S = window.__sovereign;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const aim = (x, y, z, radius, alpha, beta) => {
  const rig = S.scene().metadata.rig;
  const cam = rig.camera;
  rig.cinematicHold = true;
  if (typeof rig.setBetaOverride === 'function') rig.setBetaOverride(beta);
  const goal = cam.target.clone();
  goal.set(x, y, z);
  rig.targetGoal = goal.clone(); rig.radiusGoal = radius; rig.alphaGoal = alpha;
  cam.target.copyFrom(goal); cam.radius = radius; cam.alpha = alpha; cam.beta = beta;
};
const floorY = () => B.bodies().player.y - 1.05;
// STAGING SPENDS NO TIME (as docs/bind-rigs/bench): the walk meter's
// /api/pose is answered here with no minutes, so no roster refresh re-seats
// the wife mid-shot.
if (!window.__bindFetch) {
  const real = window.fetch.bind(window);
  window.__bindFetch = real;
  window.fetch = (u, o) => (String(u).includes('/api/pose')
    ? Promise.resolve(new Response(JSON.stringify({ ok: true, minutes: 0, date: '', time: '' }),
                                   { headers: { 'Content-Type': 'application/json' } }))
    : real(u, o));
}
// Only the wife and the lord are drawn; name plates hidden.
const tidy = () => {
  const sc = S.scene();
  for (const n of sc.transformNodes) {
    if (n.name.startsWith('wisp:live:') && !n.name.includes(WIFE) && n.isEnabled()) n.setEnabled(false);
  }
  for (const t of sc.textures) if (t.name === 'labels' && t.layer) t.layer.isEnabled = false;
};
const hold = (x, y, z, radius, alpha, beta) => {
  const sc = S.scene();
  if (window.__bindAim) sc.onBeforeRenderObservable.remove(window.__bindAim);
  window.__bindAim = sc.onBeforeRenderObservable.add(() => { aim(x, y, z, radius, alpha, beta); tidy(); });
  aim(x, y, z, radius, alpha, beta);
  tidy();
};
const ensureWife = async () => {
  const be = new URLSearchParams(location.search).get('backend');
  const room = (await (await fetch(be + '/api/room')).json()).player_room;
  if (window.__bindPinned === room && B.bodies()[WIFE]) return;
  window.__bindPinned = room;
  const pr = await fetch(be + '/api/dev/place/' + WIFE + '/' + room + '?pin_minutes=900');
  console.info('[street-bench] pinned wife in ' + room + ': ' + pr.status);
  for (const cid of Object.keys(B.bodies())) {
    if (cid === 'player' || cid === WIFE) continue;
    await fetch(be + '/api/dev/place/' + cid + '/' + CHAPEL + '?pin_minutes=900');
  }
  window.dispatchEvent(new CustomEvent('sovereign:time'));
  for (let i = 0; i < 40 && !B.bodies()[WIFE]; i++) await sleep(250);
  await sleep(2500);
};
"""


def before(where_js, pose_js, cam_js):
    """Stand her at `where_js` ([x, z, yaw]), hand the tier the turn's pose,
    hold the camera. Struck twice: a refresh in between may move her."""
    return ((LIB % (WIFE, CHAPEL)) + "\nconsole.info('[street-bench] before');\nawait ensureWife();\n"
            + "B.clear();\nawait sleep(400);\n"
            + f"const at = {where_js};\n"
            + f"const spec = {{ a: 'player', b: WIFE, verb: null, place: {{ b: at }} }};\n"
            + f"const pose = {pose_js};\n"
            + "const r = B.stage(spec);\nif (!r.ok) throw new Error('stage: ' + r.why);\n"
            + "await sleep(1500);\n"
            + "if (typeof B.turnPose !== 'function') throw new Error('no turnPose hook');\n"
            + "const t = B.turnPose(WIFE, pose);\nif (!t.ok) throw new Error('turnPose: ' + t.why);\n"
            + "await sleep(4000);\n"
            + "B.stage(spec);\nawait sleep(1200);\nB.turnPose(WIFE, pose);\nawait sleep(3500);\n"
            + "console.info('[street-bench] staged ' + JSON.stringify(B.bodies()));\n"
            + cam_js + "\nawait sleep(800);\n")


def ground_pose(verb, kind, noun):
    return (f"{{ asset_id: null, asset_name: '', verb: '{verb}', station_id: null, "
            f"kind: '{kind}', ground: {json.dumps(noun)} }}")


def bare_kneel():
    return "{ asset_id: null, asset_name: '', verb: 'kneel', station_id: null, kind: 'kneel' }"


# --- the solar: the open floor between the map table and the door -------------
FLOOR = (50.3, 50.35)
FLOOR_AT = f"[{FLOOR[0]}, {FLOOR[1]}, 0.6]"
FLOOR_CAM = (f"const fy = floorY(); hold({FLOOR[0]}, fy + 0.55, {FLOOR[1]}, 3.4, "
             f"{-HP + 0.35}, 1.12);")

# --- the camp: beside the lord, where he stands --------------------------------
CAMP_AT = "(() => { const p = B.bodies().player; return [p.x + 1.8, p.z + 0.4, -1.2]; })()"
CAMP_CAM = ("const fy = floorY(); const w = B.bodies()[WIFE];"
            f"hold(w.x, fy + 0.55, w.z, 3.6, {-HP + 0.45}, 1.1);")


def pose(name, where_js, pose_js, cam_js):
    return {"name": name, "radius": 7.0, "alpha": -HP, "beta": 0.9,
            "auto": "player", "before": before(where_js, pose_js, cam_js)}


def scenes():
    solar = [
        pose("floor_sit", FLOOR_AT, ground_pose("sit", "seat", "floor"), FLOOR_CAM),
        pose("floor_lie", FLOOR_AT, ground_pose("lie", "rest", "floor"), FLOOR_CAM),
        pose("bare_kneel", FLOOR_AT, bare_kneel(), FLOOR_CAM),
    ]
    camp = [
        pose("ground_sit", CAMP_AT, ground_pose("sit", "seat", "ground"), CAMP_CAM),
        pose("ground_kneel", CAMP_AT, ground_pose("kneel", "kneel", "ground"), CAMP_CAM),
    ]
    return [
        {"tier": "interior", "keep_of": FORT, "id": None, "standAt": None, "party": [WIFE],
         "key": "solar", "label": "Ketil's Solar", "standRoom": "Solar", "poses": solar},
        {"tier": "interior", "id": "loc_travel_camp", "name": "Roadside Camp",
         "standAt": "loc_travel_camp_room", "party": [WIFE],
         "key": "camp", "label": "The roadside camp", "poses": camp},
    ]


if __name__ == "__main__":
    only = set(sys.argv[2].split(",")) if len(sys.argv) > 2 else None
    sc = scenes()
    if only:
        for s in sc:
            s["poses"] = [p for p in s["poses"] if p["name"] in only]
        sc = [s for s in sc if s["poses"]]
    doc = {"world": {"id": "blackwatergard-392a3f"}, "prefetch": [], "scenes": sc}
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)
    print(f"{sum(len(s['poses']) for s in sc)} poses -> {sys.argv[1]}")
