"""
Ghost-figure asset pipeline — headless Blender 5.1.

Two modes:
  preview  — drape N shroud DESIGNS over contrasting BODIES and render a
             comparison gallery (the design bake-off the user picks from).
  export   — build the chosen design's archetype .glb files with shape keys.
             (Wired up after the bake-off decides the design.)

Run (from game/):
  & "C:\\Program Files\\Blender Foundation\\Blender 5.1\\blender.exe" --background
    --factory-startup --python tools/figures/build_figures.py -- --mode preview

World scale: 1 unit = 1 metre (matches the game: doors 2.16 m, walls 3.0 m).
Mannequins use real anthropometry; bodies are true metric height.
Blender frame: Z up, -Y front (glTF export converts to Y-up/+Z-front).
"""

import json
import math
import os
import sys
import time
import traceback

import bpy
from mathutils import Vector

# ---------------------------------------------------------------------------
# args / paths
# ---------------------------------------------------------------------------

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def arg(name, default=None):
    return ARGS[ARGS.index(name) + 1] if name in ARGS else default


MODE = arg("--mode", "preview")
HERE = os.path.dirname(os.path.abspath(__file__))
PREVIEW_DIR = os.path.join(HERE, "preview")
OUT_DIR = arg("--out", os.path.normpath(os.path.join(HERE, "..", "..", "public", "figures")))

SETTLE_FRAMES = 95


# ---------------------------------------------------------------------------
# anthropometry — real proportions, metres
# ---------------------------------------------------------------------------

def anthro(height_m, sex, axes=None, pose=None):
    """Mannequin dimensions from real human ratios. `axes` holds physique
    extremes as REAL cm offsets (not caricature multipliers). `pose` may
    override each arm's axis: {"L": (x,y,z), "R": (x,y,z)} with x already
    signed (−x = left). Default is an OPEN rest so arms read through cloth."""
    a = axes or {}
    p = pose or {}
    H = height_m
    fem = sex == "f"
    child = sex == "c"

    # biacromial (bone) shoulder half-width + deltoid radius
    biacromial = (0.225 if fem else 0.245) * H
    if child:
        biacromial = 0.21 * H
    shoulder_x = biacromial / 2 + a.get("shoulder_cm", 0) / 100.0
    shoulder_r = (0.052 if not child else 0.042) + a.get("buff_cm", 0) / 100.0

    hip_half = ((0.24 if fem else 0.22) * H) / 2 + a.get("hip_cm", 0) / 100.0
    waist_rx = (0.115 if fem else 0.135) * (H / 1.68) + a.get("waist_cm", 0) / 100.0
    waist_ry = waist_rx * 0.78 + a.get("belly_cm", 0) / 100.0

    chest_rx = (0.14 if fem else 0.155) * (H / 1.68) + a.get("buff_cm", 0) / 100.0 * 0.8
    chest_ry = chest_rx * (0.82 if fem else 0.75) + a.get("bust_cm", 0) / 100.0

    girth = 1.0 + a.get("girth_pct", 0) / 100.0

    head_h = H / (6.5 if child else 7.5)
    head_r = head_h * 0.36           # breadth
    head_ry = head_h * 0.44          # depth

    return {
        "H": H,
        "sex": sex,
        "z_ground": 0.0,
        "z_groin": 0.50 * H,
        "z_waist": 0.62 * H,
        "z_chest": 0.72 * H,
        "z_shoulder": 0.818 * H,
        "z_neck": 0.86 * H,
        "z_head": H - head_h * 0.5,
        "head_r": head_r,
        "head_ry": head_ry,
        "shoulder_x": shoulder_x,
        "shoulder_r": shoulder_r,
        "hip_half": hip_half,
        "waist_rx": waist_rx * girth,
        "waist_ry": waist_ry * girth,
        "chest_rx": chest_rx * girth,
        "chest_ry": chest_ry * girth,
        "arm_len": 0.31 * H,
        # A-POSE master (~41° below horizontal): drapes as cleanly as T, but
        # every runtime pose (rest sway, hail, raise) is a SMALL excursion
        # from it, so rotated sleeves never plough through the gown — the
        # standard rigging compromise, proven here via the T-pose round.
        "axisL": Vector(p.get("L", (-0.75, -0.04, -0.66))).normalized(),
        "axisR": Vector(p.get("R", (0.75, -0.04, -0.66))).normalized(),
        "hair": a.get("hair", None),  # None | 'long' | 'waist'
        "stoop_cm": a.get("stoop_cm", 0),
    }


# ---------------------------------------------------------------------------
# scene helpers
# ---------------------------------------------------------------------------

def clean_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start = 1
    bpy.context.scene.frame_end = SETTLE_FRAMES + 10


def link(ob):
    bpy.context.collection.objects.link(ob)
    return ob


def remove(ob):
    me = ob.data if ob.type == "MESH" else None
    bpy.data.objects.remove(ob, do_unlink=True)
    if me is not None and me.users == 0:
        bpy.data.meshes.remove(me)


# ---------------------------------------------------------------------------
# mannequin — skin modifier on an edge skeleton, baked to a collision mesh
# ---------------------------------------------------------------------------

def build_mannequin(name, d):
    """Collision proxy (never exported): anthropometric stick figure fleshed
    out by the skin modifier."""
    v = []
    e = []
    r = []  # (rx, ry) per vertex

    def add(pos, radius, edge_from=None):
        v.append(pos)
        r.append(radius)
        if edge_from is not None:
            e.append((edge_from, len(v) - 1))
        return len(v) - 1

    stoop = d["stoop_cm"] / 100.0

    groin = add((0, 0, d["z_groin"]), (d["waist_rx"] * 0.95, d["waist_ry"] * 0.95))
    waist = add((0, 0, d["z_waist"]), (d["waist_rx"], d["waist_ry"]), groin)
    chest = add((0, -0.01, d["z_chest"]), (d["chest_rx"], d["chest_ry"]), waist)
    neck = add((0, -stoop * 0.5, d["z_neck"]), (0.055, 0.055), chest)
    head = add((0, -stoop, d["z_head"] - stoop * 0.3), (d["head_r"], d["head_ry"]), neck)

    # legs merged into one column (a robe never resolves two legs); wide and
    # long enough that skirts rest on it instead of imploding
    knee = add((0, 0, 0.26 * d["H"]), (d["waist_rx"] * 0.8, d["waist_ry"] * 0.8), groin)
    add((0, 0, 0.10 * d["H"]), (d["waist_rx"] * 0.62, d["waist_ry"] * 0.62), knee)

    for side in (-1, 1):
        hip = add((side * d["hip_half"], 0, d["z_groin"] + 0.02), (0.055, 0.06), groin)
        sh = add((side * d["shoulder_x"], 0, d["z_shoulder"]), (d["shoulder_r"], d["shoulder_r"]), chest)
        ax = (d["axisL"] if side < 0 else d["axisR"]).copy()
        elbow_p = Vector((side * d["shoulder_x"], 0, d["z_shoulder"])) + ax * (d["arm_len"] * 0.55)
        wrist_p = Vector((side * d["shoulder_x"], 0, d["z_shoulder"])) + ax * d["arm_len"]
        # full arms (not thin stubs): the sleeve fabric drapes AROUND them and
        # cannot flip over during the settle
        elbow = add(tuple(elbow_p), (0.05, 0.05), sh)
        add(tuple(wrist_p), (0.042, 0.042), elbow)

    # hair volume: a lobe behind/below the head widens the shroud silhouette
    if d["hair"] == "long":
        add((0, 0.055, d["z_neck"] + 0.02), (d["head_r"] * 0.85, 0.05), head)
    elif d["hair"] == "waist":
        hb = add((0, 0.06, d["z_neck"]), (d["head_r"] * 0.9, 0.055), head)
        add((0, 0.07, d["z_waist"] + 0.05), (d["head_r"] * 0.65, 0.045), hb)

    me = bpy.data.meshes.new(name)
    me.from_pydata(v, e, [])
    ob = link(bpy.data.objects.new(name, me))

    ob.modifiers.new("Skin", "SKIN")
    for i, (rx, ry) in enumerate(r):
        sv = me.skin_vertices[0].data[i]
        sv.radius = (rx, ry)
    me.skin_vertices[0].data[0].use_root = True
    sub = ob.modifiers.new("Sub", "SUBSURF")
    sub.levels = 2

    # bake to a real mesh so collision sees the fleshed surface
    dg = bpy.context.evaluated_depsgraph_get()
    baked = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    col = link(bpy.data.objects.new(name + ":col", baked))
    remove(ob)

    col.modifiers.new("Collision", "COLLISION")
    col.collision.thickness_outer = 0.02
    col.collision.cloth_friction = 5.0
    return col


# ---------------------------------------------------------------------------
# robe designs — one topology per design, rings by index arithmetic
# ---------------------------------------------------------------------------

def catmull(pts, t):
    """(t, value) control points → Catmull-Rom sample."""
    k = 0
    while k < len(pts) - 2 and t > pts[k + 1][0]:
        k += 1
    p0 = pts[max(0, k - 1)][1]
    p1 = pts[k][1]
    p2 = pts[k + 1][1]
    p3 = pts[min(len(pts) - 1, k + 2)][1]
    span = pts[k + 1][0] - pts[k][0] or 1e-6
    u = min(1.0, max(0.0, (t - pts[k][0]) / span))
    u2, u3 = u * u, u * u * u
    return 0.5 * (2 * p1 + (-p0 + p2) * u +
                  (2 * p0 - 5 * p1 + 4 * p2 - p3) * u2 +
                  (-p0 + 3 * p1 - 3 * p2 + p3) * u3)


N_RADIAL = 24


def design_profile(design, d):
    """Per-design (t, radius, y_shift, z) ring plan + pin plan.
    t 0=hem → 1=top. Returns list of ring dicts."""
    H = d["H"]
    hemR = d["hip_half"] * (2.3 if design == "C" else 1.9)
    hipR = d["hip_half"] + 0.055
    waistR = max(d["waist_rx"], d["waist_ry"]) + 0.05
    chestR = max(d["chest_rx"], d["chest_ry"]) + 0.05
    shR = d["shoulder_x"] + d["shoulder_r"] + 0.04
    headR = max(d["head_r"], d["head_ry"]) + 0.045

    if design == "S":
        # The spectre, tailored: free-draping gown up to the shoulders, a
        # FITTED neckline (no loose ring to slump down the face), then a hood
        # ballooning over the head. Neck + hood fully pinned — hoods are
        # tailored and hold their shape; everything below drapes on the body.
        neckR = 0.105 * (H / 1.68)
        prof = [
            (0.00, hemR * 0.85, 0.0, 0.06),
            (0.20, hipR * 1.30, 0.0, 0.30 * H),
            (0.40, hipR * 1.08, 0.0, d["z_groin"]),
            (0.55, waistR * 1.04, 0.0, d["z_waist"]),
            (0.70, chestR * 1.02, 0.0, d["z_chest"]),
            (0.80, shR * 0.84, 0.0, d["z_shoulder"]),
            (0.855, neckR, 0.0, d["z_neck"] + 0.01),
            (0.91, headR * 1.06, -0.005, d["z_head"] + 0.02),
            (0.965, headR * 0.92, -0.01, d["z_head"] + d["H"] / 7.5 * 0.40),
            (1.00, 0.02, -0.012, d["z_head"] + d["H"] / 7.5 * 0.68),
        ]
        pin = [(0.845, 1.01, 1.0)]
    elif design == "B":
        # Veiled spectre: a sheet pinned at the crown, falling free — the
        # body reads through the cloth everywhere.
        prof = [
            (0.00, hemR * 0.9, 0.0, 0.06),
            (0.20, hipR * 1.35, 0.0, 0.30 * H),
            (0.40, hipR * 1.1, 0.0, d["z_groin"]),
            (0.55, waistR * 1.05, 0.0, d["z_waist"]),
            (0.70, chestR * 1.02, 0.0, d["z_chest"]),
            (0.80, shR, 0.0, d["z_shoulder"]),
            (0.88, headR * 1.15, 0.0, d["z_neck"] + 0.02),
            (0.96, headR, -0.01, d["z_head"] + d["H"] / 7.5 * 0.35),
            (1.00, 0.02, -0.01, d["z_head"] + d["H"] / 7.5 * 0.66),
        ]
        pin = [(0.92, 1.01, 1.0), (0.84, 0.92, 0.4)]
    elif design == "C":
        # Cloaked wanderer: deep forward hood, big flaring cloak.
        tipZ = H * 1.045
        prof = [
            (0.00, hemR, 0.0, 0.05),
            (0.18, hipR * 1.6, 0.0, 0.30 * H),
            (0.38, hipR * 1.25, 0.0, d["z_groin"]),
            (0.52, waistR * 1.15, 0.0, d["z_waist"]),
            (0.66, chestR * 1.05, 0.0, d["z_chest"]),
            (0.76, shR * 1.04, 0.0, d["z_shoulder"]),
            (0.83, 0.105, -0.01, d["z_neck"]),
            (0.90, headR * 1.12, -0.045, d["z_head"] + 0.02),
            (0.97, headR * 0.8, -0.085, tipZ - 0.02),
            (1.00, 0.02, -0.10, tipZ),
        ]
        pin = [(0.82, 1.01, 1.0), (0.72, 0.82, 0.5)]
    elif design == "D":
        # Hood-back: shroud starts at the shoulders; head + hair visible
        # (head is a separate piece at render/export time).
        prof = [
            (0.00, hemR * 0.95, 0.0, 0.06),
            (0.22, hipR * 1.4, 0.0, 0.30 * H),
            (0.42, hipR * 1.15, 0.0, d["z_groin"]),
            (0.58, waistR * 1.08, 0.0, d["z_waist"]),
            (0.74, chestR * 1.02, 0.0, d["z_chest"]),
            (0.88, shR, 0.0, d["z_shoulder"]),
            (0.95, 0.10, 0.02, d["z_neck"]),
            (1.00, 0.085, 0.035, d["z_neck"] + 0.045),
        ]
        pin = [(0.80, 1.01, 1.0), (0.72, 0.80, 0.6)]
    else:
        # A — Reference shroud: the v1 silhouette done properly with cloth.
        tipZ = H * 1.03
        prof = [
            (0.00, hemR * 0.95, 0.0, 0.05),
            (0.20, hipR * 1.35, 0.0, 0.30 * H),
            (0.40, hipR * 1.12, 0.0, d["z_groin"]),
            (0.55, waistR * 1.08, 0.0, d["z_waist"]),
            (0.68, chestR * 1.02, 0.0, d["z_chest"]),
            (0.78, shR, 0.0, d["z_shoulder"]),
            (0.85, 0.10, -0.005, d["z_neck"]),
            (0.92, headR * 1.05, -0.03, d["z_head"] + 0.03),
            (1.00, 0.02, -0.05, tipZ),
        ]
        pin = [(0.83, 1.01, 1.0), (0.74, 0.83, 0.5)]
    return prof, pin


def build_robe(name, design, d, rings=32):
    """One cloth mesh: body ring sweep (+ sleeves for hooded designs)."""
    prof, pin_plan = design_profile(design, d)
    verts, faces = [], []
    vw = []  # pin weight per vert
    uvv = []  # v parameter per vert

    def pin_at(t):
        for lo, hi, w in pin_plan:
            if lo <= t < hi:
                return w
        return 0.0

    for i in range(rings):
        t = i / (rings - 1)
        rad = catmull([(p[0], p[1]) for p in prof], t)
        ysh = catmull([(p[0], p[2]) for p in prof], t)
        z = catmull([(p[0], p[3]) for p in prof], t)
        for j in range(N_RADIAL):
            th = j / N_RADIAL * math.tau
            # slight ellipse: robes hang deeper front-back than side-to-side
            verts.append((rad * math.sin(th), rad * 0.92 * -math.cos(th) + ysh, z))
            vw.append(pin_at(t))
            uvv.append(t)
    for i in range(rings - 1):
        for j in range(N_RADIAL):
            a = i * N_RADIAL + j
            b = i * N_RADIAL + (j + 1) % N_RADIAL
            c = (i + 1) * N_RADIAL + j
            dd = (i + 1) * N_RADIAL + (j + 1) % N_RADIAL
            faces.append((a, b, dd, c))

    sleeve_meta = []
    if design != "B":  # only the round-1 veil went sleeveless
        A_R, A_N = 8, 9
        # gown yoke radius at the shoulder ring — the sleeve must anchor just
        # OUTSIDE it, or self-collision ejects the fabric across the chest
        # (narrow frames suffered this most)
        for side in (-1, 1):
            base = len(verts)
            ax = (d["axisL"] if side < 0 else d["axisR"]).copy()
            origin = Vector((side * (d["shoulder_x"] + 0.02), 0, d["z_shoulder"] + 0.025))
            u1 = Vector((0, 0, 1)).cross(ax).normalized()
            u2 = ax.cross(u1).normalized()
            for i in range(A_N):
                fr = i / (A_N - 1)
                # TRUE wrist length + cloth allowance — full arms, no stubs
                cen = origin + ax * (d["arm_len"] * 1.06 * fr)
                srad = (0.078 - 0.026 * fr + (0.012 if fr > 0.85 else 0)) * (d["H"] / 1.68)
                w = [0.8, 0.3][i] if i < 2 else 0.0
                for j in range(A_R):
                    th = j / A_R * math.tau
                    p = cen + (u1 * math.cos(th) + u2 * math.sin(th)) * srad
                    verts.append(tuple(p))
                    vw.append(w)
                    uvv.append(0.55 - 0.5 * fr)
            for i in range(A_N - 1):
                for j in range(A_R):
                    a = base + i * A_R + j
                    b = base + i * A_R + (j + 1) % A_R
                    c = base + (i + 1) * A_R + j
                    dd = base + (i + 1) * A_R + (j + 1) % A_R
                    faces.append((a, b, dd, c))
            sleeve_meta.append((base, A_R * A_N, side))

    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    ob = link(bpy.data.objects.new(name, me))

    vg = ob.vertex_groups.new(name="pin")
    for idx, w in enumerate(vw):
        if w > 0:
            vg.add([idx], w, "REPLACE")

    ob["sleeves"] = sleeve_meta
    ob["uvv"] = uvv
    return ob


def add_cloth(ob):
    mod = ob.modifiers.new("Cloth", "CLOTH")
    s = mod.settings
    s.quality = 10
    s.mass = 0.3
    s.tension_stiffness = 15
    s.compression_stiffness = 15
    s.shear_stiffness = 5
    s.bending_model = "ANGULAR"
    s.bending_stiffness = 3.0  # wool, not silk — resists the paper-crumple
    s.air_damping = 1.0
    s.vertex_group_mass = "pin"
    s.pin_stiffness = 1.0
    c = mod.collision_settings
    c.collision_quality = 4
    c.distance_min = 0.015
    c.use_self_collision = True  # sleeves must rest ON the robe, not inside it
    c.self_distance_min = 0.008
    return mod


def settle(frames=SETTLE_FRAMES):
    sc = bpy.context.scene
    sc.frame_set(1)
    for f in range(1, frames + 1):
        sc.frame_set(f)


def capture(ob):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg)
    me = ev.to_mesh()
    n = len(me.vertices)
    flat = [0.0] * (n * 3)
    me.vertices.foreach_get("co", flat)
    ev.to_mesh_clear()
    return flat


# ---------------------------------------------------------------------------
# preview rendering — ghost-look material, dark stage, one camera
# ---------------------------------------------------------------------------

def ghost_material(gold=True):
    m = bpy.data.materials.new("ghost")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    trans = nt.nodes.new("ShaderNodeBsdfTransparent")
    emis = nt.nodes.new("ShaderNodeEmission")
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    lw.inputs["Blend"].default_value = 0.62
    ramp.color_ramp.elements[0].position = 0.05
    ramp.color_ramp.elements[0].color = (0.06, 0.05, 0.04, 1)
    ramp.color_ramp.elements[1].position = 0.85
    col = (1.0, 0.78, 0.34, 1) if gold else (0.55, 0.75, 1.0, 1)
    ramp.color_ramp.elements[1].color = col
    emis.inputs["Strength"].default_value = 3.2
    nt.links.new(lw.outputs["Fresnel"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], emis.inputs["Color"])
    nt.links.new(trans.outputs["BSDF"], mix.inputs[1])
    nt.links.new(emis.outputs["Emission"], mix.inputs[2])
    lw2 = nt.nodes.new("ShaderNodeLayerWeight")
    lw2.inputs["Blend"].default_value = 0.55
    nt.links.new(lw2.outputs["Fresnel"], mix.inputs["Fac"])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    m.blend_method = "BLEND"
    return m


def render_stage(path, subjects, tall=1.9):
    """Camera + dark world + ground reference line, render to jpg."""
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 48
    sc.cycles.use_denoising = True
    sc.render.resolution_x = 520
    sc.render.resolution_y = 720
    sc.render.image_settings.file_format = "JPEG"
    sc.render.image_settings.quality = 88
    world = bpy.data.worlds.new("w")
    sc.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs[0].default_value = (0.012, 0.014, 0.02, 1)
    bg.inputs[1].default_value = 1.0

    # a faint ground disc for scale grounding
    bpy.ops.mesh.primitive_circle_add(vertices=48, radius=0.9, fill_type="NGON",
                                      location=(0, 0, 0.001))
    disc = bpy.context.active_object
    dm = bpy.data.materials.new("ground")
    dm.use_nodes = True
    dbsdf = dm.node_tree.nodes["Principled BSDF"]
    dbsdf.inputs["Base Color"].default_value = (0.05, 0.045, 0.04, 1)
    dbsdf.inputs["Roughness"].default_value = 1.0
    disc.data.materials.append(dm)

    cam_d = bpy.data.cameras.new("cam")
    cam = link(bpy.data.objects.new("cam", cam_d))
    cam.location = (0.0, -3.1, tall * 0.52)
    cam.rotation_euler = (math.radians(88), 0, 0)
    sc.camera = cam

    key = bpy.data.lights.new("key", "AREA")
    key.energy = 60
    key.size = 3
    kl = link(bpy.data.objects.new("key", key))
    kl.location = (1.5, -2.0, 2.2)
    kl.rotation_euler = (math.radians(55), 0, math.radians(35))

    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)


# ---------------------------------------------------------------------------
# preview flow
# ---------------------------------------------------------------------------

DESIGNS = {
    "A": "Reference shroud — full forward hood, closed robe, sleeves",
    "B": "Veiled spectre — sheet pinned at the crown, body reads through, no sleeves",
    "C": "Cloaked wanderer — deep hood, wide flaring cloak, sleeves",
    "D": "Hood-back — shroud from the shoulders, bare head + hair silhouette",
}

BODIES = {
    "mean_man": dict(h=1.68, sex="m", axes={}),
    "broad_smith": dict(h=1.80, sex="m",
                        axes={"shoulder_cm": 4.0, "buff_cm": 2.5, "girth_pct": 20,
                              "waist_cm": 5.0, "belly_cm": 4.0}),
    # hair volume deferred — this round is torso+arms (it snagged the veil)
    "slight_lady": dict(h=1.57, sex="f",
                        axes={"shoulder_cm": -3.0, "waist_cm": -3.5, "girth_pct": -14,
                              "bust_cm": 6.5, "hip_cm": 2.5}),
    "child": dict(h=1.10, sex="c", axes={}),
}

# Poses for the interactive bake-off — arm axes with x already signed.
POSES = {
    "rest": {},
    # the reference image's gesture: right arm reaching forward
    "hail": {"R": (0.30, -0.82, -0.48)},
    "raised": {"L": (-0.72, -0.28, -0.63), "R": (0.72, -0.28, -0.63)},
}

# Round 3: T-POSE masters of the reworked spectre — the viewer poses the
# arms LIVE via the exported pseudo-bone weights (the exact runtime system).
MESH_SET = [
    ("S", "rest", "mean_man"), ("S", "rest", "broad_smith"),
    ("S", "rest", "slight_lady"), ("S", "rest", "child"),
]


def arm_weights(verts, d):
    """Per-vertex pseudo-bone data, computed geometrically along each arm's
    ACTUAL axis (works for any master pose): side (-1/0/+1) and weight 0..1
    ramping outward from the shoulder. Cloth hanging under the arm (within a
    lateral band of the axis) swings with it; the gown torso stays put."""
    out = []
    pivots = {
        -1: (Vector((-d["shoulder_x"], 0, d["z_shoulder"])), d["axisL"]),
        1: (Vector((d["shoulder_x"], 0, d["z_shoulder"])), d["axisR"]),
    }
    for v in verts:
        P = Vector(v)
        side_pick, w_pick = 0, 0.0
        for side, (piv, ax) in pivots.items():
            rel = P - piv
            t = rel.dot(ax) / d["arm_len"]
            lateral = (rel - ax * rel.dot(ax)).length
            if 0.04 < t < 1.35 and lateral < 0.20 and abs(P.x) > d["shoulder_x"] * 0.72:
                w = max(0.0, min(1.0, (t - 0.04) / 0.28))
                if w > w_pick:
                    side_pick, w_pick = side, w
        out.append((side_pick, w_pick))
    return out


def drape_one(design, pose_key, body_key):
    """Sim one (design, pose, body) and freeze the settled cloth. Returns
    (robe object, anthro dims)."""
    clean_scene()
    body = BODIES[body_key]
    d = anthro(body["h"], body["sex"], body["axes"], POSES[pose_key])
    man = build_mannequin("man", d)
    robe = build_robe("robe", design, d)
    add_cloth(robe)
    settle()

    flat = capture(robe)
    n0 = len(robe.data.vertices)
    if len(flat) != n0 * 3:
        raise RuntimeError(f"vertex count changed in sim: {len(flat)//3} vs {n0}")
    robe.modifiers.clear()
    robe.data.vertices.foreach_set("co", flat)
    robe.data.update()
    remove(man)  # ghost only — the flesh was scaffolding
    return robe, d


def sphere_geometry(center, scale, segments=18, rings=12):
    """UV-sphere triangles as plain arrays (for design D's head/hair in the
    exported preview meshes)."""
    vs, tris = [], []
    for i in range(rings + 1):
        phi = math.pi * i / rings
        for j in range(segments):
            th = math.tau * j / segments
            vs.append((center[0] + scale[0] * math.sin(phi) * math.cos(th),
                       center[1] + scale[1] * math.sin(phi) * math.sin(th),
                       center[2] + scale[2] * math.cos(phi)))
    for i in range(rings):
        for j in range(segments):
            a = i * segments + j
            b = i * segments + (j + 1) % segments
            c = (i + 1) * segments + j
            dd = (i + 1) * segments + (j + 1) % segments
            tris.append((a, b, dd))
            tris.append((a, dd, c))
    return vs, tris


def mesh_arrays(robe, d, design):
    """Triangulated positions/normals/indices for the web viewer, with design
    D's head + hair merged in."""
    me = robe.data
    verts = [tuple(v.co) for v in me.vertices]
    tris = []
    for poly in me.polygons:
        vv = list(poly.vertices)
        if len(vv) == 4:
            tris.append((vv[0], vv[1], vv[2]))
            tris.append((vv[0], vv[2], vv[3]))
        else:
            tris.append(tuple(vv[:3]))

    if design == "D":
        base = len(verts)
        hv, ht = sphere_geometry((0, -0.005, d["z_head"]),
                                 (d["head_r"], d["head_ry"], d["H"] / 7.5 * 0.55))
        verts += hv
        tris += [(a + base, b + base, c + base) for a, b, c in ht]
        if d["hair"]:
            base = len(verts)
            hv, ht = sphere_geometry((0, 0.05, d["z_neck"] + 0.04),
                                     (d["head_r"] * 0.9, 0.07,
                                      0.16 if d["hair"] == "long" else 0.30))
            verts += hv
            tris += [(a + base, b + base, c + base) for a, b, c in ht]

    # smooth vertex normals from face accumulation
    nrm = [[0.0, 0.0, 0.0] for _ in verts]
    for a, b, c in tris:
        va, vb, vc = Vector(verts[a]), Vector(verts[b]), Vector(verts[c])
        fn = (vb - va).cross(vc - va)
        for idx in (a, b, c):
            nrm[idx][0] += fn.x
            nrm[idx][1] += fn.y
            nrm[idx][2] += fn.z
    for n in nrm:
        ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2) or 1.0
        n[0] /= ln
        n[1] /= ln
        n[2] /= ln
    return verts, nrm, tris


def pack_mesh(verts, nrm, tris, h):
    """Quantize for the artifact: int16 positions, int8 normals, uint16 idx."""
    import array
    import base64 as b64

    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    cx, cy, cz = ((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2, (max(zs) + min(zs)) / 2)
    ext = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)) / 2 or 1.0
    pq = array.array("h")
    for v in verts:
        pq.append(int(round((v[0] - cx) / ext * 32767)))
        pq.append(int(round((v[1] - cy) / ext * 32767)))
        pq.append(int(round((v[2] - cz) / ext * 32767)))
    nq = array.array("b")
    for n in nrm:
        nq.append(int(round(n[0] * 127)))
        nq.append(int(round(n[1] * 127)))
        nq.append(int(round(n[2] * 127)))
    iq = array.array("H")
    for t in tris:
        iq.extend(t)
    return {
        "nv": len(verts),
        "nt": len(tris),
        "h": h,
        "center": [cx, cy, cz],
        "ext": ext,
        "pos": b64.b64encode(pq.tobytes()).decode(),
        "nrm": b64.b64encode(nq.tobytes()).decode(),
        "idx": b64.b64encode(iq.tobytes()).decode(),
    }


def run_preview():
    """Round-2 bake-off: drape the MESH_SET, export quantized meshes for the
    interactive web viewer + a couple of sanity renders for the risky poses."""
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    t0 = time.time()
    items = []
    for design, pose_key, body_key in MESH_SET:
        robe, d = drape_one(design, pose_key, body_key)
        verts, nrm, tris = mesh_arrays(robe, d, design)
        item = pack_mesh(verts, nrm, tris, d["H"])
        aw = arm_weights(verts, d)
        import array as _arr
        import base64 as _b64
        sides = _arr.array("b", (s for s, _ in aw))
        wts = _arr.array("B", (int(round(w * 255)) for _, w in aw))
        item["armS"] = _b64.b64encode(sides.tobytes()).decode()
        item["armW"] = _b64.b64encode(wts.tobytes()).decode()
        item["pivotL"] = [-d["shoulder_x"], 0.0, d["z_shoulder"]]
        item["pivotR"] = [d["shoulder_x"], 0.0, d["z_shoulder"]]
        item.update({
            "id": f"{design}_{pose_key}_{body_key}",
            "design": design,
            "pose": pose_key,
            "body": body_key,
        })
        items.append(item)
        n_arm = sum(1 for s, _ in aw if s != 0)
        print(f"[mesh] {item['id']}: {item['nv']} verts, {item['nt']} tris, {n_arm} arm verts")

    out = os.path.join(PREVIEW_DIR, "meshes.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"items": items, "built": time.strftime("%Y-%m-%d %H:%M")}, f)
    print(f"[preview] complete in {time.time() - t0:.0f}s — {out}")


# ---------------------------------------------------------------------------

def main():
    try:
        if MODE == "preview":
            run_preview()
        else:
            print(f"mode {MODE} not wired yet (export lands after the design pick)")
            sys.exit(2)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
    sys.exit(0)


main()
