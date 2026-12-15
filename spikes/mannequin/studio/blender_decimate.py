"""Runs INSIDE Blender (headless):
    blender -b --factory-startup -P blender_decimate.py -- in.npz out.npz

in.npz:  V (n,3) float, F (m,3) int, w (n,) float vertex-group weights,
         ratio (float), factor (float), sym (int 0/1)
out.npz: V (k,3), F (j,3)

Blender's own quadric edge-collapse (the Decimate modifier, COLLAPSE), with a
vertex group steering where it may collapse and X symmetry. Used once, offline,
to cut the studio head's topology; nothing at runtime depends on Blender.
"""
import sys

import bpy
import numpy as np

args = sys.argv[sys.argv.index("--") + 1:]
d = np.load(args[0])
V, F, w = d["V"], d["F"], d["w"]
bpy.ops.wm.read_factory_settings(use_empty=True)
me = bpy.data.meshes.new("head")
me.from_pydata([tuple(map(float, v)) for v in V], [], [tuple(map(int, f)) for f in F])
me.update()
ob = bpy.data.objects.new("head", me)
bpy.context.scene.collection.objects.link(ob)
vg = ob.vertex_groups.new(name="keep")
for i, x in enumerate(w):
    vg.add([i], float(x), "REPLACE")
m = ob.modifiers.new("dec", "DECIMATE")
m.decimate_type = "COLLAPSE"
m.ratio = float(d["ratio"])
m.vertex_group = "keep"
m.vertex_group_factor = float(d["factor"])
m.invert_vertex_group = bool(int(d["invert"])) if "invert" in d else False
m.use_symmetry = bool(int(d["sym"]))
m.symmetry_axis = "X"
m.use_collapse_triangulate = True
bpy.context.view_layer.objects.active = ob
dg = bpy.context.evaluated_depsgraph_get()
oe = ob.evaluated_get(dg)
me2 = oe.to_mesh()
V2 = np.array([v.co[:] for v in me2.vertices])
F2 = np.array([p.vertices[:] for p in me2.polygons])
np.savez(args[1], V=V2, F=F2)
print("DECIMATED", len(V), "->", len(V2), "verts,", len(F2), "faces")
