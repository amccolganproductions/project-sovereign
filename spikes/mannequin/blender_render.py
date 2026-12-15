"""Runs INSIDE Blender (headless):  blender -b --factory-startup -P blender_render.py -- job.json

job.json = {
  "items":  [{"glb": path, "x": metres, "z": metres, "label": str}],
  "views":  [{"out": png, "dir": [x, y, z] (camera looks ALONG -dir, glTF frame),
              "ortho_scale": m (optional), "target": [x, y, z] (optional)}],
  "res": [w, h], "mode": "shade" | "mask_fade" | "mask_ao",
  "frame": int (optional: evaluate imported animation at this frame)
}

Colour comes from the GLB itself: garment primitives carry their dye in
`extras.hex` (read here straight from the file's JSON chunk, so the preview
shows what the contract says); the body is a neutral clay. A mi-parti part
(`extras.dye2_hex`) shows `hex` on the figure's right and `dye2_hex` on its
left, split at object-space x = 0 as the contract specifies; `fabric: mail`
is shaded a little metallic. AO (COLOR_0.G) is
multiplied in, so the bake is visible; mask modes show COLOR_0.R or .G alone.
"""
import json
import math
import struct
import sys

import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
job = json.load(open(args[0]))
mode = job.get("mode", "shade")

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = job.get("res", [1600, 900])
scene.render.film_transparent = False
scene.view_settings.view_transform = "Standard"
world = bpy.data.worlds.new("w")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
bg.inputs[0].default_value = (0.62, 0.64, 0.68, 1) if mode == "shade" else (0.05, 0.05, 0.3, 1)
bg.inputs[1].default_value = 0.55 if mode == "shade" else 1.0


def glb_json(path):
    raw = open(path, "rb").read()
    jl = struct.unpack_from("<I", raw, 12)[0]
    return json.loads(raw[20:20 + jl])


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def srgb_to_lin(c):
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def make_material(name, rgb, ao=True, rgb2=None, fabric=None, trim_rgb=None, lining_rgb=None):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    outn = nt.nodes.new("ShaderNodeOutputMaterial")
    attr = nt.nodes.new("ShaderNodeVertexColor")
    attr.layer_name = "Color"
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(attr.outputs["Color"], sep.inputs[0])
    if mode == "shade":
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Roughness"].default_value = 0.85
        if fabric == "mail":
            # preview only: mail reads by shading (the VIEW lane's job)
            bsdf.inputs["Metallic"].default_value = 0.7
            bsdf.inputs["Roughness"].default_value = 0.42
        base = nt.nodes.new("ShaderNodeRGB")
        base.outputs[0].default_value = (*srgb_to_lin(rgb), 1)
        if rgb2 is not None:
            # mi-parti, as the contract says: `hex` on the figure's RIGHT half,
            # `dye2_hex` on its LEFT (x > 0), split by the sign of POSITION.x
            # (object space; the importer keeps glTF x as Blender x)
            tc = nt.nodes.new("ShaderNodeTexCoord")
            sx = nt.nodes.new("ShaderNodeSeparateXYZ")
            gt = nt.nodes.new("ShaderNodeMath")
            gt.operation = "GREATER_THAN"
            gt.inputs[1].default_value = 0.0
            b2 = nt.nodes.new("ShaderNodeRGB")
            b2.outputs[0].default_value = (*srgb_to_lin(rgb2), 1)
            mx = nt.nodes.new("ShaderNodeMix")
            mx.data_type = "RGBA"
            nt.links.new(tc.outputs["Object"], sx.inputs[0])
            nt.links.new(sx.outputs["X"], gt.inputs[0])
            nt.links.new(gt.outputs[0], mx.inputs["Factor"])
            nt.links.new(base.outputs[0], mx.inputs[6])
            nt.links.new(b2.outputs[0], mx.inputs[7])
            base = mx
            base_out = mx.outputs[2]
        else:
            base_out = base.outputs[0]
        if trim_rgb is not None:
            # TRIM (contract): COLOR_0.B between 0.3 and 0.75 is painted trim_hex
            g1 = nt.nodes.new("ShaderNodeMath")
            g1.operation = "GREATER_THAN"
            g1.inputs[1].default_value = 0.3
            l1 = nt.nodes.new("ShaderNodeMath")
            l1.operation = "LESS_THAN"
            l1.inputs[1].default_value = 0.75
            both = nt.nodes.new("ShaderNodeMath")
            both.operation = "MULTIPLY"
            nt.links.new(sep.outputs[2], g1.inputs[0])
            nt.links.new(sep.outputs[2], l1.inputs[0])
            nt.links.new(g1.outputs[0], both.inputs[0])
            nt.links.new(l1.outputs[0], both.inputs[1])
            tc_ = nt.nodes.new("ShaderNodeRGB")
            tc_.outputs[0].default_value = (*srgb_to_lin(trim_rgb), 1)
            mt = nt.nodes.new("ShaderNodeMix")
            mt.data_type = "RGBA"
            nt.links.new(both.outputs[0], mt.inputs["Factor"])
            nt.links.new(base_out, mt.inputs[6])
            nt.links.new(tc_.outputs[0], mt.inputs[7])
            base_out = mt.outputs[2]
        if lining_rgb is not None:
            # LINING (contract): a garment's inside (back faces) is lining_hex
            geo = nt.nodes.new("ShaderNodeNewGeometry")
            lc = nt.nodes.new("ShaderNodeRGB")
            lc.outputs[0].default_value = (*srgb_to_lin(lining_rgb), 1)
            ml = nt.nodes.new("ShaderNodeMix")
            ml.data_type = "RGBA"
            nt.links.new(geo.outputs["Backfacing"], ml.inputs["Factor"])
            nt.links.new(base_out, ml.inputs[6])
            nt.links.new(lc.outputs[0], ml.inputs[7])
            base_out = ml.outputs[2]
        if ao:
            mul = nt.nodes.new("ShaderNodeMix")
            mul.data_type = "RGBA"
            mul.blend_type = "MULTIPLY"
            mul.inputs["Factor"].default_value = 1.0
            nt.links.new(base_out, mul.inputs[6])
            nt.links.new(sep.outputs[1], mul.inputs[7])
            nt.links.new(mul.outputs[2], bsdf.inputs["Base Color"])
        else:
            nt.links.new(base_out, bsdf.inputs["Base Color"])
        nt.links.new(bsdf.outputs[0], outn.inputs[0])
    else:
        em = nt.nodes.new("ShaderNodeEmission")
        ch = 0 if mode == "mask_fade" else 1
        # gamma 2.2 so the DISPLAYED grey equals the stored value
        gm = nt.nodes.new("ShaderNodeMath")
        gm.operation = "POWER"
        gm.inputs[1].default_value = 2.2
        nt.links.new(sep.outputs[ch], gm.inputs[0])
        nt.links.new(gm.outputs[0], em.inputs[0])
        nt.links.new(em.outputs[0], outn.inputs[0])
    return m


SKIN = (0.80, 0.74, 0.68)
all_objs = []
for it in job["items"]:
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=it["glb"])
    new = [o for o in bpy.data.objects if o not in before]
    js = glb_json(it["glb"])
    hexes, hexes2, fabrics, trims, linings = {}, {}, {}, {}, {}
    for mat in js.get("materials", []):
        ex = mat.get("extras", {})
        if "hex" in ex:
            hexes[mat["name"]] = hex_rgb(ex["hex"])
        if "trim_hex" in ex:
            trims[mat["name"]] = hex_rgb(ex["trim_hex"])
        if "lining_hex" in ex:
            linings[mat["name"]] = hex_rgb(ex["lining_hex"])
        if "dye2_hex" in ex:
            hexes2[mat["name"]] = hex_rgb(ex["dye2_hex"])
        if "fabric" in ex:
            fabrics[mat["name"]] = ex["fabric"]
    for o in new:
        if o.parent is None:
            o.location.x += it.get("x", 0.0)
            # Blender is Z-up; the importer turned glTF +Z (forward) into -Y
            o.location.y -= it.get("z", 0.0)
            o.location.z += it.get("y", 0.0)
        if o.type == "MESH":
            for slot in o.material_slots:
                if slot.material is None:
                    continue
                nm = slot.material.name.split(".")[0]
                rgb = hexes.get(slot.material.name, hexes.get(nm, SKIN))
                slot.material = make_material(nm + "_pv", rgb,
                                              rgb2=hexes2.get(slot.material.name, hexes2.get(nm)),
                                              fabric=fabrics.get(slot.material.name, fabrics.get(nm)),
                                              trim_rgb=trims.get(slot.material.name, trims.get(nm)),
                                              lining_rgb=linings.get(slot.material.name, linings.get(nm)))
            for p in o.data.polygons:
                p.use_smooth = True
    all_objs += new

if "frame" in job:
    scene.frame_set(job["frame"])
bpy.context.view_layer.update()

# lights (Blender frame: glTF (x, y, z) -> (x, -z, y))
def add_sun(name, rot, energy):
    l = bpy.data.lights.new(name, "SUN")
    l.energy = energy
    o = bpy.data.objects.new(name, l)
    scene.collection.objects.link(o)
    o.rotation_euler = [math.radians(a) for a in rot]
    return o


if mode == "shade":
    add_sun("key", (50, 0, 30), 3.2)
    add_sun("fill", (70, 0, -140), 1.0)
    add_sun("rim", (100, 0, 180), 1.4)

# bounds of everything
pts = []
for o in all_objs:
    if o.type == "MESH":
        dg = bpy.context.evaluated_depsgraph_get()
        oe = o.evaluated_get(dg)
        me = oe.to_mesh()
        pts += [oe.matrix_world @ v.co for v in me.vertices]
        oe.to_mesh_clear()
lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
centre = (lo + hi) / 2

cam_data = bpy.data.cameras.new("cam")
cam = bpy.data.objects.new("cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
for v in job["views"]:
    d = Vector(v["dir"])
    d = Vector((d.x, -d.z, d.y)).normalized()          # glTF -> Blender
    rot = (-d).to_track_quat("-Z", "Y")
    if "frame_above" in v:                              # glTF y threshold
        vpts = [p for p in pts if p.z >= v["frame_above"]]
    else:
        vpts = pts
    right = rot @ Vector((1, 0, 0))
    up = rot @ Vector((0, 1, 0))
    if "target" in v:
        tgt = Vector((v["target"][0], -v["target"][2], v["target"][1]))
    else:
        # frame the projected bounds, whatever the view direction
        xs = [p.dot(right) for p in vpts]
        ys = [p.dot(up) for p in vpts]
        zs = [p.dot(d) for p in vpts]
        tgt = (right * 0.5 * (min(xs) + max(xs)) + up * 0.5 * (min(ys) + max(ys))
               + d * 0.5 * (min(zs) + max(zs)))
    cam.location = tgt + d * 20.0
    cam.rotation_euler = rot.to_euler()
    cam_data.type = "ORTHO"
    aspect = scene.render.resolution_x / scene.render.resolution_y
    if "ortho_scale" in v:
        cam_data.ortho_scale = v["ortho_scale"]
    else:
        w = max(p.dot(right) for p in vpts) - min(p.dot(right) for p in vpts)
        h = max(p.dot(up) for p in vpts) - min(p.dot(up) for p in vpts)
        cam_data.ortho_scale = 1.06 * max(w, h * aspect)
    cam_data.clip_end = 100
    scene.render.filepath = v["out"]
    bpy.ops.render.render(write_still=True)
    print("RENDERED", v["out"])
