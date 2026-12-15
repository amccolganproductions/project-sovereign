"""Runs INSIDE Blender (headless) -- the wardrobe lane's preview renderer:

    blender -b --factory-startup -P wardrobe/blender_wardrobe.py -- job.json

The spike's blender_render.py (same job format) plus what the viewer material
does and that one does not:
  * TRIM: where COLOR_0.B is between 0.3 and 0.75 the part is painted
    extras.trim_hex (the chemise edge, a buckle, a jewel, a fur edging);
  * LINING: back faces are painted extras.lining_hex when present;
  * fabric shading cues: plate polished metal, mail duller metal, fur matt
    and a little darker in the hollows (AO pushed harder).
Mi-parti (dye2_hex) as blender_render.py. AO (COLOR_0.G) multiplied in.
A view may set "target" [x, y, z] and "ortho_scale" (close-ups).
"""
import json
import math
import struct
import sys

import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
job = json.load(open(args[0]))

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
bg.inputs[0].default_value = (0.62, 0.64, 0.68, 1)
bg.inputs[1].default_value = 0.55


def glb_json(path):
    raw = open(path, "rb").read()
    jl = struct.unpack_from("<I", raw, 12)[0]
    return json.loads(raw[20:20 + jl])


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def lin(c):
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def rgb_node(nt, c):
    n = nt.nodes.new("ShaderNodeRGB")
    n.outputs[0].default_value = (*lin(c), 1)
    return n.outputs[0]


def mix(nt, fac, a, b, blend="MIX"):
    m = nt.nodes.new("ShaderNodeMix")
    m.data_type = "RGBA"
    m.blend_type = blend
    if isinstance(fac, float):
        m.inputs["Factor"].default_value = fac
    else:
        nt.links.new(fac, m.inputs["Factor"])
    nt.links.new(a, m.inputs[6])
    nt.links.new(b, m.inputs[7])
    return m.outputs[2]


def math_node(nt, op, a, b=None):
    m = nt.nodes.new("ShaderNodeMath")
    m.operation = op
    if isinstance(a, float):
        m.inputs[0].default_value = a
    else:
        nt.links.new(a, m.inputs[0])
    if b is not None:
        if isinstance(b, float):
            m.inputs[1].default_value = b
        else:
            nt.links.new(b, m.inputs[1])
    return m.outputs[0]


def make_material(name, ex, skin=False):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.use_backface_culling = False
    nt = m.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    outn = nt.nodes.new("ShaderNodeOutputMaterial")
    attr = nt.nodes.new("ShaderNodeVertexColor")
    attr.layer_name = "Color"
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(attr.outputs["Color"], sep.inputs[0])
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.85
    fabric = ex.get("fabric")
    col = rgb_node(nt, hex_rgb(ex["hex"]) if "hex" in ex else (0.80, 0.74, 0.68))
    if "dye2_hex" in ex:
        tc = nt.nodes.new("ShaderNodeTexCoord")
        sx = nt.nodes.new("ShaderNodeSeparateXYZ")
        nt.links.new(tc.outputs["Object"], sx.inputs[0])
        gt = math_node(nt, "GREATER_THAN", sx.outputs["X"], 0.0)
        col = mix(nt, gt, col, rgb_node(nt, hex_rgb(ex["dye2_hex"])))
    if "trim_hex" in ex:
        b = sep.outputs[2]
        t = math_node(nt, "MULTIPLY", math_node(nt, "GREATER_THAN", b, 0.3),
                      math_node(nt, "LESS_THAN", b, 0.75))
        col = mix(nt, t, col, rgb_node(nt, hex_rgb(ex["trim_hex"])))
    if "lining_hex" in ex:
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        col = mix(nt, geo.outputs["Backfacing"], col, rgb_node(nt, hex_rgb(ex["lining_hex"])))
    ao = sep.outputs[1]
    if fabric == "fur":
        ao = math_node(nt, "POWER", ao, 1.8)
    col = mix(nt, 1.0, col, ao, "MULTIPLY")
    nt.links.new(col, bsdf.inputs["Base Color"])
    if fabric == "mail":
        bsdf.inputs["Metallic"].default_value = 0.7
        bsdf.inputs["Roughness"].default_value = 0.42
    elif fabric == "plate":
        bsdf.inputs["Metallic"].default_value = 0.9
        bsdf.inputs["Roughness"].default_value = 0.28
    elif fabric in ("gilt", "gold", "metal"):
        bsdf.inputs["Metallic"].default_value = 0.85
        bsdf.inputs["Roughness"].default_value = 0.35
    elif fabric == "fur":
        bsdf.inputs["Roughness"].default_value = 1.0
    elif fabric in ("silk", "velvet"):
        bsdf.inputs["Roughness"].default_value = 0.6
    elif fabric == "leather":
        bsdf.inputs["Roughness"].default_value = 0.6
    nt.links.new(bsdf.outputs[0], outn.inputs[0])
    return m


all_objs = []
for it in job["items"]:
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=it["glb"])
    new = [o for o in bpy.data.objects if o not in before]
    js = glb_json(it["glb"])
    exs = {mat["name"]: mat.get("extras", {}) for mat in js.get("materials", [])}
    for o in new:
        if o.parent is None:
            o.location.x += it.get("x", 0.0)
            o.location.y -= it.get("z", 0.0)
            o.location.z += it.get("y", 0.0)
        if o.type == "MESH":
            for slot in o.material_slots:
                if slot.material is None:
                    continue
                nm = slot.material.name
                ex = exs.get(nm, exs.get(nm.split(".")[0], {}))
                slot.material = make_material(nm + "_pv", ex)
            for p in o.data.polygons:
                p.use_smooth = True
    all_objs += new

bpy.context.view_layer.update()


def add_sun(name, rot, energy):
    l = bpy.data.lights.new(name, "SUN")
    l.energy = energy
    o = bpy.data.objects.new(name, l)
    scene.collection.objects.link(o)
    o.rotation_euler = [math.radians(a) for a in rot]
    return o


add_sun("key", (50, 0, 30), 3.2)
add_sun("fill", (70, 0, -140), 1.0)
add_sun("rim", (100, 0, 180), 1.4)

pts = []
for o in all_objs:
    if o.type == "MESH":
        dg = bpy.context.evaluated_depsgraph_get()
        oe = o.evaluated_get(dg)
        me = oe.to_mesh()
        pts += [oe.matrix_world @ v.co for v in me.vertices]
        oe.to_mesh_clear()

cam_data = bpy.data.cameras.new("cam")
cam = bpy.data.objects.new("cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
for v in job["views"]:
    d = Vector(v["dir"])
    d = Vector((d.x, -d.z, d.y)).normalized()
    rot = (-d).to_track_quat("-Z", "Y")
    right = rot @ Vector((1, 0, 0))
    up = rot @ Vector((0, 1, 0))
    if "target" in v:
        tgt = Vector((v["target"][0], -v["target"][2], v["target"][1]))
    else:
        xs = [p.dot(right) for p in pts]
        ys = [p.dot(up) for p in pts]
        zs = [p.dot(d) for p in pts]
        tgt = (right * 0.5 * (min(xs) + max(xs)) + up * 0.5 * (min(ys) + max(ys))
               + d * 0.5 * (min(zs) + max(zs)))
    cam.location = tgt + d * 20.0
    cam.rotation_euler = rot.to_euler()
    cam_data.type = "ORTHO"
    aspect = scene.render.resolution_x / scene.render.resolution_y
    if "ortho_scale" in v:
        cam_data.ortho_scale = v["ortho_scale"]
    else:
        w = max(p.dot(right) for p in pts) - min(p.dot(right) for p in pts)
        h = max(p.dot(up) for p in pts) - min(p.dot(up) for p in pts)
        cam_data.ortho_scale = 1.06 * max(w, h * aspect)
    cam_data.clip_end = 100
    scene.render.filepath = v["out"]
    bpy.ops.render.render(write_still=True)
    print("RENDERED", v["out"])
