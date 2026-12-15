"""Write the look-bench scenes file for the bind-rig stills.

    <MAIN>/backend/.venv/Scripts/python.exe docs/bind-rigs/bench/make_scenes.py <out.json> [pose,pose...]
    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --scenes <out.json> \\
        --backend-port 8061 --vite-port 5191 --out <shots dir>

World: the probe testbed (blackwatergard-392a3f). The lord (Count Ketil) and
his wife (Fiona) are staged in his solar (the Lord's Bed: its two places and
its foot edge; the open floor by the door) and the great hall (a bench). Each
pose's `before` clears any hold, forces one bind variant through
window.__sovereignBinds (the tier's OWN staging then places the bodies),
waits for the walks and the settle, strikes the hold once more (a roster
refresh may have moved a body meanwhile), and holds the camera on the
furnishing every frame — so a before and an after shot share one camera.
Anyone else in the room is sent to the chapel first, pinned there.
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
const st = (rx, suffix) => B.stations().find((s) => new RegExp(rx).test(s.name)
  && (!suffix || s.id.endsWith(suffix)));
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
// STAGING SPENDS NO TIME. The walk meter bills every metre the lord's body
// moves (POST /api/pose), a billed minute refreshes the roster, and a refresh
// re-seats the wife at her rota's station mid-shot. The bench's walks are
// stagecraft, not the lord walking: they are answered here with no minutes.
if (!window.__bindFetch) {
  const real = window.fetch.bind(window);
  window.__bindFetch = real;
  window.fetch = (u, o) => (String(u).includes('/api/pose')
    ? Promise.resolve(new Response(JSON.stringify({ ok: true, minutes: 0, date: '', time: '' }),
                                   { headers: { 'Content-Type': 'application/json' } }))
    : real(u, o));
}
// The rig eases, re-targets on a walk and re-pitches by zoom, so the aim is
// written every frame for as long as the shot lasts.
// Only the two bodies of the hold are in shot: anyone the chapel pin did not
// move (an attendant keeps to his lord's room) is hidden, and so are the name
// plates, every frame.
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
// The wife is placed by the bench, but a soul out of her rota is re-homed on
// the next tick: pin her here. Everyone else goes to the chapel, pinned.
const ensureWife = async () => {
  const be = new URLSearchParams(location.search).get('backend');
  const room = (await (await fetch(be + '/api/room')).json()).player_room;
  if (window.__bindPinned === room && B.bodies()[WIFE]) return;
  window.__bindPinned = room;
  const pr = await fetch(be + '/api/dev/place/' + WIFE + '/' + room + '?pin_minutes=900');
  console.info('[bind-bench] pinned wife in ' + room + ': ' + pr.status);
  for (const cid of Object.keys(B.bodies())) {
    if (cid === 'player' || cid === WIFE) continue;
    await fetch(be + '/api/dev/place/' + cid + '/' + CHAPEL + '?pin_minutes=900');
  }
  window.dispatchEvent(new CustomEvent('sovereign:time'));
  for (let i = 0; i < 40 && !B.bodies()[WIFE]; i++) await sleep(250);
  await sleep(2500);
};
"""


def before(spec_js, cam_js, wait_ms=6000, tail=""):
    return ((LIB % (WIFE, CHAPEL)) + "\nconsole.info('[bind-bench] before');\nawait ensureWife();\n"
            + "B.clear();\nawait sleep(400);\n"
            + f"const spec = {spec_js};\nconst r = B.stage(spec);\n"
            + "if (!r.ok) throw new Error('stage: ' + r.why);\n"
            + f"await sleep({wait_ms});\n"
            # Struck once more: anything a refresh moved goes back.
            + "B.stage(spec);\nawait sleep(3000);\n"
            + "console.info('[bind-bench] staged ' + JSON.stringify(B.bodies()));\n"
            + cam_js + "\nawait sleep(800);\n" + tail)


def spec(verb, variant, by, on=None, nature="tender", away=None, place=None, sa=None, sb=None):
    parts = [f"a: 'player', b: '{WIFE}'", f"verb: {json.dumps(verb)}",
             f"variant: {json.dumps(variant)}", f"by: {json.dumps(by)}", f"on: {json.dumps(on)}",
             f"nature: '{nature}'", f"away: {json.dumps(away)}"]
    if place:
        parts.append(f"place: {place}")
    if sa or sb:
        parts.append(f"stations: {{ a: {sa or 'undefined'}, b: {sb or 'undefined'} }}")
    return "{ " + ", ".join(parts) + " }"


def pose(room, name, spec_js, cam_js, tail=""):
    return {"name": name, "target": f"room:{room}", "radius": 7.0, "alpha": -HP, "beta": 0.9,
            "before": before(spec_js, cam_js, tail=tail)}


# --- the solar: the Lord's Bed, its two places --------------------------------------
BED = "st(\"Lord's Bed\", '%s')"
SLOT_A = f"[{BED % ':a'}.id, 'rest']"
SLOT_B = f"[{BED % ':b'}.id, 'rest']"
EDGE_A = f"[{BED % ':a'}.id, 'seat']"
# From the open side of the bed (+x), a little toward its foot, looking in.
BED_CAM = (f"const bd = {BED % ':a'}; const fy = floorY();"
           "hold(bd.x + 0.3, fy + 0.62, bd.z - 0.15, 3.1, 0.42, 1.0);")
# Beside the bed, where the astride body starts from.
BESIDE_BED = f"{{ a: [{BED % ':a'}.x + 1.3, {BED % ':a'}.z + 0.2, -1.57] }}"
# The bed's foot edge: a host seated there faces out over the foot (+z).
EDGE_CAM = (f"const bd = {BED % ':a'}; const fy = floorY();"
            "hold(bd.seat.x + 0.1, fy + 0.72, bd.seat.z + 0.35, 3.3, %s, 1.12);")
FRONT_OF_EDGE = f"{{ b: [{BED % ':a'}.seat.x + 1.0, {BED % ':a'}.seat.z + 1.2, -1.57] }}"

# --- the solar: open floor between the map table and the door -------------------
FLOOR = (50.3, 50.35)
FLOOR_PLACE = f"{{ a: [{FLOOR[0] - 0.5}, {FLOOR[1]}, 1.5708], b: [{FLOOR[0] + 0.5}, {FLOOR[1]}, -1.5708] }}"
FLOOR_CAM = f"const fy = floorY(); hold({FLOOR[0]}, fy + %s, {FLOOR[1]}, %s, %s, %s);"


def floor_cam(alpha=-HP + 0.35, lift=0.8, radius=3.3, beta=1.14):
    return FLOOR_CAM % (lift, radius, alpha, beta)


# The spin is a one-shot turn as the variant BEGINS: a still of it has to be
# taken mid-turn, so the hold is struck again just before the shutter (the
# bench shoots ~2.5 s after `before` returns; the turn runs ~2.4 s).
RESTRIKE = "setTimeout(() => { B.clear(); setTimeout(() => B.stage(spec), 60); }, 1350);"

# --- the great hall: a bench ----------------------------------------------------------
BENCH = "0d65ec0293e4"
BENCH_CAM = (f"const bn = st('^Bench$', '{BENCH}:b'); const fy = floorY();"
             "hold(bn.x - 0.4, fy + 0.7, bn.z - 0.2, 3.3, %s, 1.02);")
BENCH_A = f"[st('^Bench$', '{BENCH}:a').id, 'seat']"
BENCH_B = f"[st('^Bench$', '{BENCH}:b').id, 'seat']"


def scenes():
    edge_alpha = 0.35
    solar = [
        pose("Solar", "lying", spec("embrace", "lying", "a", sa=SLOT_A, sb=SLOT_B), BED_CAM),
        pose("Solar", "on_top", spec("embrace", "on_top", "a", nature="intimate", sa=SLOT_A, sb=SLOT_B),
             BED_CAM),
        pose("Solar", "underneath", spec("embrace", "underneath", "a", nature="intimate",
                                         sa=SLOT_A, sb=SLOT_B), BED_CAM),
        # bf1107 A-POSE-2: the state a ROLE SWAP leaves — he was on top (and
        # gave up his place on the bed), now she is: she holds her half, he
        # holds none. Before the fix neither body found a shape.
        pose("Solar", "on_top_swap", spec("embrace", "on_top", "b", nature="intimate",
                                          place=BESIDE_BED, sb=SLOT_B), BED_CAM),
        pose("Solar", "astride", spec("embrace", "astride", "a", on="a", nature="intimate",
                                      place=BESIDE_BED, sb=SLOT_B), BED_CAM),
        pose("Solar", "handhold_lying", spec("hold_hands", "beside", "a", sa=SLOT_A, sb=SLOT_B), BED_CAM),
        pose("Solar", "lap_sideways", spec("embrace", "lap_sideways", "a", on="b", place=FRONT_OF_EDGE,
                                           sa=EDGE_A), EDGE_CAM % edge_alpha),
        pose("Solar", "lap_facing", spec("embrace", "lap_facing", "a", on="b", nature="intimate",
                                         place=FRONT_OF_EDGE, sa=EDGE_A), EDGE_CAM % edge_alpha),
        pose("Solar", "lap_away", spec("embrace", "lap_away", "a", on="b", place=FRONT_OF_EDGE,
                                       sa=EDGE_A), EDGE_CAM % edge_alpha),
        pose("Solar", "kneel_before_seated", spec("embrace", "kneel_before_seated", "b", nature="intimate",
                                                  place=FRONT_OF_EDGE, sa=EDGE_A), EDGE_CAM % edge_alpha),
        pose("Solar", "from_behind", spec("embrace", "from_behind", "b", place=FLOOR_PLACE),
             floor_cam(alpha=-0.75)),
        pose("Solar", "waist", spec("embrace", "waist", "a", place=FLOOR_PLACE), floor_cam()),
        pose("Solar", "kneel_before_standing", spec("embrace", "kneel_before_standing", "a",
                                                    nature="intimate", place=FLOOR_PLACE), floor_cam()),
        pose("Solar", "kneeling", spec("kiss", "kneeling", "a", place=FLOOR_PLACE), floor_cam(lift=0.55)),
        pose("Solar", "kneeling_forward", spec("embrace", "kneeling_forward", "b", nature="intimate",
                                               place=FLOOR_PLACE), floor_cam(lift=0.5)),
        pose("Solar", "spin", spec("dance", "spin", "b", place=FLOOR_PLACE), floor_cam(), tail=RESTRIKE),
        pose("Solar", "handhold_standing", spec("hold_hands", None, None, place=FLOOR_PLACE),
             floor_cam(alpha=-HP)),
        pose("Solar", "facing_away", spec(None, None, None, away="b", place=FLOOR_PLACE), floor_cam()),
    ]
    hall = [
        pose("Great Hall", "handhold_seated", spec("hold_hands", "beside", "a", sa=BENCH_A, sb=BENCH_B),
             BENCH_CAM % (-HP - 0.75)),
        pose("Great Hall", "kiss_seated", spec("kiss", "beside", "a", sa=BENCH_A, sb=BENCH_B),
             BENCH_CAM % (-HP - 0.75)),
    ]
    base = {"tier": "interior", "keep_of": FORT, "id": None, "standAt": None, "party": [WIFE]}
    return [
        {**base, "key": "solar", "label": "Ketil's Solar", "standRoom": "Solar", "poses": solar},
        {**base, "key": "hall", "label": "The Great Hall", "standRoom": "Great Hall", "poses": hall},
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
