# Mannequin GLB contract (as built)

The BAKE lane writes these files; the VIEW lane loads, poses and shades them.
Everything below is what the code in this folder actually emits, checked by
reading the files back (`preview.py` verifies every GLB with pygltflib, trimesh
and its own reader before rendering). Where this differs from the brief, the
difference is called out under **Deviations**.

## Files

| file | what |
|---|---|
| `out/body_<cid>.glb` | one soul's rigged, faceless body (M1) |
| `out/body_neutral.glb` | the gender-neutral adult every garment is authored on |
| `out/dressed_<cid>.glb` | the same body wearing its ROLLED outfit, as far as it is built (M2) |
| `out/proof_<garment>_<cid>.glb` | M2 proofs: kirtle / cote / mantle on every body it suits |
| `out/proof_sets.json` | which souls each proof was made for |
| `out/garments/<key>.npz` | the garment BINDINGS -- the data map a client would ship (committed) |
| `out/souls.json` | every soul: world record, fit, outfit values + sentence, what is built, per-part counts |
| `out/poses.json` | pose tables: `rest`, `arms_down`, `seated` (absolute local quaternions) |
| `out/axes.json` | the measured joint-axis table below, as data |
| `out/MILESTONE_BODIES.json` | the M1 hand-off marker |

`<cid>` is the character id exactly as in the world (uuid4 or `ch_<crc32hex>`).

## Frame and units

glTF 2.0 binary, **Y-up, metres, right-handed, the figure faces +Z**, its own
left hand at **+X**. Feet on **y = 0** in the rest pose; the hips joint sits on
x = z = 0. (Anny is Z-up facing -Y; the bake maps `(x, y, z) -> (x, z, -y)`,
det +1, so nothing is mirrored and Anny's `.L` is the figure's left.)

The rest (bind) pose is Anny's A-pose: arms ~42 degrees out from the body,
elbows bent ~45 degrees with the forearms forward.

## Skeleton

One skin, one skeleton, **21 joints**, parent before child, node names as
below. `skin.skeleton` is `root`. The mesh node sits at the scene root with an
identity transform (glTF ignores a skinned mesh node's own transform).
(A DRESSED figure of the wardrobe bake carries 4 or 5 garment-only joints
after these 21 -- 25 or 26 in all. The 21 below, their order, their frames and
the body's own skin are unchanged by them: see "Cloth helper joints".)

| # | joint | parent | Anny source bone | folds in (their weight moved here) |
|---|---|---|---|---|
| 0 | `root` | - | (added) | nothing: zero weight, a floor-level handle at (0,0,0) to place/turn the figure |
| 1 | `hips` | root | `root` (pelvis) | `pelvis.L`, `pelvis.R` |
| 2 | `spine_lower` | hips | `spine05` | `spine04` |
| 3 | `spine_mid` | spine_lower | `spine03` | `spine02`, `breast.L/.R` |
| 4 | `chest` | spine_mid | `spine01` | - |
| 5 | `neck` | chest | `neck01` | `neck02`, `neck03` |
| 6 | `head` | neck | `head` | eyes, jaw, tongue, every facial bone; the whole egg cap |
| 7 / 11 | `clavicle.L/.R` | chest | `clavicle` | `shoulder01` |
| 8 / 12 | `upperarm.L/.R` | clavicle | `upperarm01` | `upperarm02` (twist) |
| 9 / 13 | `forearm.L/.R` | upperarm | `lowerarm01` | `lowerarm02` (twist) |
| 10 / 14 | `hand.L/.R` | forearm | `wrist` | every finger and metacarpal bone |
| 15 / 18 | `thigh.L/.R` | hips | `upperleg01` | `upperleg02` |
| 16 / 19 | `shin.L/.R` | thigh | `lowerleg01` | `lowerleg02` |
| 17 / 20 | `foot.L/.R` | shin | `foot` | every toe bone |

Reduction is Anny 0.6's own `RigConfig.bones_to_remove` (each removed bone's
weight goes to its nearest kept ancestor), then 6 passes of neighbour-averaging
over the mesh to widen each weight transition by a few centimetres (without it,
lowering the arm left a step at the deltoid), then the four largest influences
per vertex, renormalised. **JOINTS_0 is UNSIGNED_BYTE, WEIGHTS_0 is FLOAT, at
most 4 non-zero, summing to 1.**

Every joint's frame is **Anny's shared reference orientation** (the same
rotation for every body) placed at that body's own joint position. Consequence,
measured: **the rest LOCAL rotation of every joint is identical on all nine
bodies** (max difference 0.000 degrees); only the node translations (bone
lengths) differ. See "posing" for why this, and not Anny's per-body frames.

## Posing

A pose is a table `{joint: quaternion [x, y, z, w]}` of **local** rotations.
Because the rest locals are identical on every body, the two ways of writing a
pose are interchangeable and **one table poses every body**:

* **absolute**: `node.rotation = table[joint]` (joints not listed keep rest);
* **delta**: `node.rotation = rest[joint] * delta` (post-multiply, so `delta`
  turns the bone about its OWN local axes; `rest` is `poses.json["rest"]`).

`out/poses.json` holds `rest`, `arms_down` (arms hanging, elbows soft) and
`seated` (hips and knees at 90 degrees, forearms forward) -- authored once on
the neutral body by aim goals (`poses.py`) and applied unchanged to all nine.
How well one table agrees across bodies (`contract_axes.py`, the largest angle
between any two bodies' posed limb): upper arm 4.5, forearm 7.7, thigh 4.5,
shin 4.9 degrees -- which is simply how much their rest A-poses differ. (With
Anny's per-body cached frames instead, the same table scattered the arms by 20
degrees: those frames wobble up to 18 degrees round the limbs body to body.)

Seated: the table only bends joints. Lowering the figure onto a seat is the
VIEW lane's job (translate `root`, or `hips`); the previews simply drop each
posed figure until its lowest vertex touches y = 0.

Blender's own skinning, driven by a one-key glTF animation of the `seated`
table, produces the same mesh as ours
(`out/preview/skin_check_blender_vs_ours_*.png`), so the skin data and the
"absolute local quaternion" semantics hold in a standard consumer.

### What each local axis does (measured on `body_neutral.glb`)

`contract_axes.py` rotates each joint +30 degrees about its local +X, +Y, +Z
(a delta, as above) and reports where the bone's limb goes, in body terms
(left = +X, up = +Y, forward = +Z). "twist" = the axis runs along the limb.
The bracket is that local axis's direction in body space at rest.

| joint | local +X -> +30 deg | local +Y -> +30 deg | local +Z -> +30 deg |
|---|---|---|---|
| `hips` (limb = hips->chest) | (+1.00, 0, 0) torso tips **forward** | (0, 0, -1.00) torso leans left | (0, +1.00, 0) twist (turns toward the figure's left) |
| `spine_lower` | (+1.00, 0, 0) **forward** bend | (0, +0.91, -0.42) twist | (0, +0.42, +0.91) side-bend right |
| `spine_mid` | (+1.00, 0, 0) **forward** bend | (0, +1.00, +0.02) twist | (0, -0.02, +1.00) side-bend right |
| `chest` | (+1.00, 0, 0) **forward** bend | (0, +0.99, +0.16) twist | (0, -0.16, +0.99) side-bend right |
| `neck` | (+1.00, 0, 0) **forward** (chin down) | (0, +0.94, +0.34) twist | (0, -0.34, +0.94) tilt right |
| `head` (limb = face, +Z) | (+1.00, 0, 0) **nods down** | (0, +1.00, -0.04) turns to its left | (0, +0.04, +1.00) twist = tilts right |
| `clavicle.L` | (+0.20, -0.98, +0.09) shoulder **forward** | (+0.98, +0.21, +0.03) twist | (-0.05, +0.08, +1.00) shoulder **up** (shrug) |
| `clavicle.R` | (+0.20, +0.98, -0.09) shoulder **forward** | (-0.98, +0.21, +0.03) twist | (+0.05, +0.08, +1.00) shoulder **down** |
| `upperarm.L` | (-0.76, -0.64, +0.06) arm swings **forward+up** | (+0.64, -0.76, +0.03) twist | (+0.03, +0.06, +1.00) arm **raises sideways** (abduct) |
| `upperarm.R` | (-0.76, +0.64, -0.06) arm swings **forward+up** | (-0.64, -0.76, +0.03) twist | (-0.03, +0.06, +1.00) arm **lowers to the side** (adduct) |
| `forearm.L` | (-0.75, -0.66, +0.05) elbow **flexes** (hand up, forward, inward) | (+0.51, -0.53, +0.68) twist | (-0.42, +0.54, +0.73) off-hinge |
| `forearm.R` | (-0.75, +0.66, -0.05) elbow **flexes** | (-0.51, -0.53, +0.68) twist | (+0.42, +0.54, +0.73) off-hinge |
| `hand.L` / `hand.R` | (-0.82, -/+0.57, -/+0.03) wrist bends the hand up and inward (the same sense as the elbow's flexion) | (+/-0.31, -0.50, +0.81) twist | wrist side-bend |
| `thigh.L` / `thigh.R` | (+1.00, 0, 0) leg swings **back** (so hip flexion, sitting, is **negative**) | (0, -0.96, +0.27) twist | (0, -0.27, -0.96) L: swings right (adducts) / R: swings right (abducts) |
| `shin.L` / `shin.R` | (+1.00, +/-0.09, 0) knee **flexes** (shin back and up) | (+/-0.09, -0.99, -0.06) twist | knee side-bend (do not use) |
| `foot.L` / `foot.R` | (+1.00, 0, 0) toes **down** (plantar-flex) | (0, -0.46, +0.89) twist | (0, -0.89, -0.46) roll |

Rules of thumb, true for every body: **forward bend of spine, neck and head,
knee and elbow flexion, and toes-down are all +X on both sides; hip flexion
(sitting) is -X; the upper arm's side raise is +Z on the left and -Z on the
right** (likewise the clavicle's shrug). The left/right X axes are the same
motion; the Z axes of arm and clavicle are mirrored.

## Vertex data (per primitive, nothing else)

`POSITION` (float3), `NORMAL` (float3), `JOINTS_0` (ubyte4), `WEIGHTS_0`
(float4), `COLOR_0` (float4). No TEXCOORD, no tangents: five vertex buffers,
three to spare under WebGPU's 8.

**COLOR_0 is data, not colour** -- turn vertex colours OFF in any stock material
(Babylon multiplies COLOR_0 into albedo by default).

| channel | meaning |
|---|---|
| **R** | **leg-fade mask.** 0 at and above mid-thigh, 1 at the sole. Computed per body from the REST-pose height `y` against that body's own joints: a monotone PCHIP curve through mid-thigh (halfway hip->knee) = 0, knee = 0.5, ankle = 0.9, sole (y = 0) = 1, flat at both ends. Garments get the same function of their own rest height, so a floor-length hem fades exactly as a shin does. |
| **G** | **baked ambient occlusion**, 1 = open. 64 cosine rays per vertex against the whole figure (body AND every garment, so under-layers darken), 30 cm reach, gamma 1.6, two smoothing passes. Baked in the rest pose. |
| **B** | 0 on the body, 1 on garments. |
| **A** | reserved, 1. |

Normals on the body come from the full-resolution Anny mesh (smoothed), not
from the 2.4k-triangle LOD: shading follows the true surface and hides most
decimation facets. The egg cap has its own geometric normals.

## Primitives, materials, extras

One mesh, **one primitive per part**, each with a material of the same name:
`body`, and `garment:<id>` for each garment (M2). Material colour is a neutral
placeholder; **the dye lives in extras**, never in COLOR_0.

* body primitive extras: `{"part": "body"}`
* garment primitive extras, as built:
  `{"garment": id, "slot": "body"|"outer"|..., "dye": name, "hex": "#rrggbb",
  "fabric": ..., "pattern": "plain"|"mi_parti"|"striped_hem", "len": ...,
  "sleeve"?: ..., "trim"?: ..., "dye2"?: name, "dye2_hex"?: "#rrggbb",
  "rolled_len"?/"rolled_sleeve"?: (the rolled value where the built cut
  differs), "stand_in_for"?: catalogue id, "proof_only"?: true}`.
  `stand_in_for` = this built garment is showing a rolled garment not built
  yet (a cote for a cotehardie, a kirtle for a lady's cotehardie); `proof_only`
  = not in the soul's rolled outfit (the proof mantles).
  **Mi-parti** (`dye2_hex` present): the garment's `hex` covers the figure's
  RIGHT half and `dye2_hex` its LEFT half, split by the sign of the bind-pose
  `POSITION.x` (x > 0 = the figure's left = dye2). The vertex shader has the
  bind-pose position before skinning, so no extra attribute is needed.
  (The BAKE lane's Blender previews show `hex` only.)
* In `dressed_`/`proof_` files the **body primitive keeps every vertex** (the
  canonical body vertex order, same as `body_<cid>.glb`) but only the faces
  the hide mask kept -- see the garment framework below.
* The same extras are mirrored onto the part's **material** (Babylon's
  `ExtrasAsMetadata` surfaces material and node extras, not primitive ones).

File-level extras sit on the glTF root and are mirrored on `asset`, the scene
and the mesh node (Babylon: `mesh.metadata.gltf.extras`):
`{"cid", "name", "age", "sex": "M"|"F"|"neutral", "height_cm", "weight_kg"`
(the sheet's), `"height_cm_achieved", "weight_kg_achieved", "joints": [21
names in skin order], "contract"}`.

## The body

* Anny 0.6.0, `notoes_collapse10pc` LOD (still offered in 0.6), MakeHuman-derived
  CC0 mesh. Never the smpl/smplx topologies.
* Height and mass solved on the full mesh with the spike's three-lever
  gradient fit (height 3x mass), parameters reused on the LOD.
* **Faceless head**: the 586 LOD faces that the segmentation calls
  head/face/eyes/mouth are DROPPED, leaving one 18-vertex loop round the upper
  neck; a cap of 11 rings + a pole is stitched onto it (18 round for the two
  neck rings, 36 round above) on an egg fitted to that body's own head: crown
  height, back of skull, brow, chin and cranial width (ears excluded; breadth
  never under 0.82 of depth), long axis leaning back 8 degrees, narrower toward
  the chin. The loop is eased onto a smooth curve and its azimuths taken by arc
  length -- the raw segmentation edge is jagged and doubles back in plan, which
  put a fold down the face on the first try. No lid, lip or eye opening
  survives; `fold_report` checks the cap is manifold with consistent winding
  and no dihedral over ~65 degrees on every body.
* Per body: **1,305 vertices, 2,606 triangles** (1,868 body + 738 cap).

## The garment framework (M2)

MakeHuman's proxy method: **author once on the neutral body in the rest pose,
bind, and fit any soul by a sparse map of that soul's body vertices.**

Code: `garments/` -- `base.py` (bodies, binding, apply, skin weights),
`tailor.py` (cutting and sewing: bodice, skirt, lip, hull drape), `fit.py`
(per-soul fitting, layering, hide mask), one module per garment
(`kirtle.py`, `cote.py`, `mantle.py`), and the registry in `__init__.py`.
`dress.py` rolls outfits (`outfit_values.roll_outfit`, consumed read-only) and
writes the GLBs.

### The binding (`out/garments/<id>__<param>-<value>....npz`)

Per garment vertex: 3 body vertex indices (`tri`), 3 weights summing to 1
(`bary`), an offset (`offset`) and a mode (`mode`). Plus the garment's
`faces`, its authoring `zone`s, `rim_src` (which edge vertex each rolled-edge
vertex rolls from), its SKIN (`joints`, `weights` -- computed once on the
neutral: Anny's weights are template data, identical on every body, so these
are too), `neutral_V` (the authored shape), and `meta` (id, slot, layer,
opaque, params, counts). Two modes:

* **surface** (cloth ON the body: bodices, sleeves, the cloak's yoke): the
  closest body triangle, barycentric weights, the offset in the local frame
  there -- N = interpolated smoothed body normal, T = world up projected onto
  the tangent plane, B = N x T -- scaled by the body's height / the neutral's.
* **hang** (cloth hanging clear: skirts, hems, the cloak below the shoulders):
  MakeHuman's mhclo scheme -- the nearest body VERTEX in each of three regions
  (left leg, right leg, pelvis; or left leg, right leg, torso for the cloak),
  inverse-square distance weights, and a WORLD-axis offset scaled by the
  height ratio. (Tying a skirt vertex to one leg's surface folded the skirt
  wherever neighbours chose different legs; the anchors already carry the
  body's girth, so scaling offsets by girth as well doubled it.)

`apply_binding(binding, body, neutral)` = sum of 3 weighted body vertices +
frame-rotated or world offset: each garment vertex depends on 3 body vertices.

### Fitting a soul (`garments/fit.py`, all in the rest pose)

1. apply the binding;
2. smooth the FIT, not the garment: D = fitted - neutral shape is Taubin-smoothed
   over the garment mesh (4 passes; 12 on hanging cloth) and added back to the
   neutral shape -- takes out the small folds a curvier body's binding makes,
   keeps every authored flute and rolled edge. A fixed linear operator on the
   binding's output, so part of the map;
3. cloth ON the body is pushed >= 4 mm off the skin, and lifted wherever the
   skin still pokes through between cloth vertices (samples at body vertices,
   edge midpoints and face centres; rolled edges and openings are exempt);
4. each layer is pushed >= 8 mm outside every lower `LAYER` the same two ways;
   an OUTER layer (a cloak, `LAYER >= 3`) is also checked in the `arms_down`
   pose (arms hang against a cloak that the A-pose holds clear of them), and
   the push carried back to the rest pose;
5. the module's optional `post_fit` (the mantle keeps each column flaring);
6. **hide mask**: body faces an opaque garment covers are DROPPED (MakeHuman
   `delete_verts`). A body vertex is hidden if it is under the cloth (closest
   cloth point within 3 cm and >= 4 cm from an opening -- 1.5 cm if the skin is
   already at or through the cloth), or if every sight line a game camera
   could use (the normal and eight directions 50 degrees off it, none from
   below the horizon) is blocked and the normal's own line hits cloth; the
   second set is eroded one ring so openings never gap when posed. A face is
   dropped when all three of its vertices are hidden;
7. COLOR_0: the leg fade from that body's joints (garments too), AO baked over
   the whole figure (body + every garment), B = 1 on garments.

### Garment skin weights

From the bound body vertices (weighted by `bary`), except cloth below the
crotch (`SKIRT_ZONES`), which blends toward shared **skirt weights**: split
between the legs by how far across it hangs (50/50 on the midline), between
thigh and shin by height (a seated skirt drapes from the knee instead of
standing out like a plank), and with a little hips at the seat. So a skirt
never tears between the legs when the figure sits. The mantle carries no arm
weight at all (it hangs from the torso).

These are the weights a BINDING stores. In the wardrobe bake the hanging
cloth's leg weights are handed, after the fit, to garment-only helper joints
that the player drives: see "Cloth helper joints" at the end of this file.

### Adding a garment: one module + one registry line

Write `garments/<id>.py` (read `kirtle.py` first -- the smallest complete example) defining `ID`
(the catalogue id), `SLOT`, `LAYER` (0 skin, 1 body garments, 3 outer),
`OPAQUE`, `BIND = {zone: ("surface", (joint groups)) | ("hang1"|"hang2",
(grp, grp, grp))}`, `SKIRT_ZONES`, and `author(neutral, params) -> {"V", "F",
"zone"}` built from `tailor` pieces (every free edge through `tailor.lip`).
Optional: `weights(W_bound, garment, neutral)`, `post_fit(P, binding, body)`.
Then add `"<id>": <module>` to `REGISTRY` in `garments/__init__.py`, and (if
the catalogue rolls it) a `params_for` line in `dress.py`. Nothing else
changes: `build()` binds it and computes its weights, `fit()` layers it and
drops what it covers, `dress.py` exports it under this contract.

### As built

| garment | variants built | vertices | triangles |
|---|---|---|---|
| `kirtle` | floor / tight | 736 | 1,392 |
| `cote` | knee or ankle x tight or wide | 640 / 736 | 1,200 / 1,392 |
| `mantle` | calf | 755 | 1,408 |

* **kirtle**: the body's own torso and arm faces lifted 9.5 mm (7.5 mm on the
  arms) and smoothed so the cloth bridges the body's detail; round neck at the
  base of the neck; sleeves cut square to the forearm at the wrist; a
  floor-length skirt of six rings from the hips, each column the taut hull of
  the body under it plus a 12.5-degree flare, 12 soft flutes; every edge rolled.
* **cote**: loose (2.6 cm) through the chest, cinched to 7 mm where a belt sits
  low on the waist with a little blouse above it, sleeves to the wrist (or
  widening to a bell for `sleeve: wide`), a skirt to just below the knee (or
  the ankle) with an 8-degree flare and 8 flutes.
* **mantle**: a small standing collar, crossing the shoulders, a full cone to
  mid-calf, soft folds deepening to the hem. **Worn thrown back**: the front
  edges start at the collarbones and fall BEHIND the arms, so the arms are
  free in every pose. (A closed wrap over hanging arms looked right standing,
  but a seated figure's hands came out through its sides: the cloak cannot
  follow the arms without swinging into them from the A-pose. A true wrap
  needs two cloak-panel joints; not done.)

Per soul, the body keeps 1,630 - 1,940 of its 2,606 triangles once dressed.

## Deviations from the brief

* **21 joints, not "roughly 25-40".** The brief's own list (root/pelvis, three
  spine, neck, head, clavicles, upper arm, forearm, one-bone hand, thigh, shin,
  foot) is exactly 20; the 21st is a zero-weight floor `root` so a figure can be
  placed without moving its hips. Twist bones were folded in rather than kept,
  so a pose table never has to drive them. Well under the 40 cap.
* **Joint frames are Anny's shared reference orientation, not each body's own
  cached frame** -- see Posing for the measurement that decided it. Both are
  Anny's shape-stable orientation data; the shared one is what makes one pose
  table fit every body.
* **Garment binding offsets**: the brief's local surface frame is used for
  cloth on the body; cloth hanging clear uses MakeHuman's own mhclo scheme (3
  vertices from 3 regions, world offset), with a height-only scale. Both are
  3 body vertices + weights + an offset per garment vertex.
* **A fixed smoothing of the fit displacement and a per-soul layering push are
  part of fitting**, not only the binding: the binding alone reproduces the
  neutral exactly but leaves small folds and chord poke-through on curvier
  bodies. Both are deterministic, garment-topology operators a client can run.
* **The mantle is worn thrown back** over the shoulders (arms free), not
  wrapped over the arms -- see above.
* **`dressed_` files show the rolled outfit only where a garment is built.**
  Unbuilt rolled garments (hose, shoes, belts, veils, chaperons, coifs, the
  mail hauberk...) are listed per soul in `souls.json` (`not_built_yet`);
  where the VISIBLE torso garment is unbuilt a built one of the same cut
  stands in and says so (`stand_in_for`). No soul rolled a mantle, so the
  mantles are proofs only (`proof_mantle_*.glb`, `proof_only: true`).

## The CLOTHES lane (appended; branch `mannequin-clothes`)

Everything below the neck the catalogue rolls, each one module in
`garments/` plus a line in the registry's own clothes block
(`garments/__init__.py`), each fitted and shown on ALL EIGHT bodies
(`dress_clothes.py` -> `out/proof_<set>_<cid>.glb`, sets listed in
`out/proof_sets.json`). `dress.py` now dresses every soul in every rolled
garment that is built.

| garment | variant (params) | LAYER | vertices | triangles |
|---|---|---|---|---|
| `hose` | - | 0 | 588 | 1,090 (250-730 left once shoes/boots and a covering garment drop what they contain) |
| `shoes` | - (the pair) | 0 | 242 | 442 (221 a foot) |
| `boots` | `len` calf / knee (the pair) | 0 | 270 / 350 | 498 / 646 (249 / 323 a foot) |
| `cotehardie` | `len` hip / knee: the man's | 2 | 676 / 716 | 1,256 / 1,336 |
| `cotehardie` | `len` floor: the lady's | 2 | 786 | 1,466 |
| `hauberk` | `sleeve` tight / short | 1 | 738 / 718 | 1,370 / 1,328 |
| `jupon` | hip | 2 | 579 | 1,044 |
| `habit` | floor, wide | 1 | 744 | 1,396 |
| `hip_belt` | - | 2.5 | 192 | 336 |
| `waist_belt` | - (with its tongue) | 2.5 | 222 | 384 |
| `girdle` | - (with its long end) | 2.5 | 208 | 358 |
| `cord` | - (knotted end) | 2.5 | 214 | 368 |
| `surcoat_sideless` (proof) | floor | 2 | 845 | 1,501 |
| `houppelande` (proof) | `len` knee / floor | 2 | 748 / 788 | 1,404 / 1,484 |

LAYER may be fractional (the meta stores a float): the belts sit at 2.5, over
every body/over garment and under a cloak (3) -- and below 3 so `fit.fit`'s
cloak-only arms-down check never touches them. The houppelande is 2, not a
cloak's 3, for the same reason (its own sleeves hold the arms). Footwear shares
the hose's LAYER 0 on purpose (`footwear.py`).

**Contract points.**
* COLOR_0 on every new part as specified (R leg fade from each body's own
  joints -- boots and hose fade with the legs; G AO; B = 1; A = 1).
* **Soles on the floor**: footwear clamps its sole to y = 0 (`post_fit`), so
  the rest pose still stands on y = 0.
* **Mi-parti** exactly as specified (`hex` on the figure's right, `dye2_hex`
  on its left, by bind-pose x); the Blender previews now SHOW it
  (`blender_render.py`), e.g. King Harald's cotehardie and Sir Baldwin's jupon.
  `fabric: "mail"` (the hauberk) is the view lane's cue for a mail shader; the
  preview shades it a little metallic.
* **Under-layer faces may be dropped** where an outer garment covers them, so
  a garment primitive, like the body, can carry vertices no face uses.
* Trim (`ermine`, `fur`, `gilt_buttons`) stays in extras only; no trim colour
  is modelled (the sideless surcoat's openings carry a heavy rolled edge for
  the fur's volume, in the garment's own dye).
* Belts: a four-ring band plus, for three of them, a hanging end, all one
  primitive. The band takes the body's own weights where it sits, the same
  for every ring of a column (so it stays straight), and the hip belt is bound
  like the skirt top it sits on (hang) -- with pelvis-only weights a seated
  figure's belt stood off the small of the back. The ends blend into skirt
  weights down their length, so seated they lie along the lap.

**Framework additions -- all additive and opt-in; a module that sets none of
them behaves exactly as before.**
* `fit.fit`: an optional module hook `fit_over(P, binding, body, lower_parts)`,
  called after `post_fit` with the fitted parts of lower LAYER. The belts use
  it to sit on what they are buckled over; this lane's body and over garments
  use `cut.relayer` -- see "the rim trap".
* `dress.assemble` calls `garments/cover.py`'s `drop_covered` after the body's
  hide mask: a garment whose module sets `COVERS_UNDER = True` drops the faces
  of lower layers it CONTAINS (inside it, clear of its openings);
  `COVERS_UNDER = ("hose",)` names garments whatever their layer (footwear).
  It stops an inner skirt coming out through a seated outer one, and saves
  ~1,000 triangles per layered figure. Containment only: the body's
  sight-line test, used garment over garment, cut holes in boots between the
  legs.
* `dress.params_for` falls back to a module's own `params_for(layer)`;
  `dress.plan_outfit` builds every registered torso layer (the hauberk under
  the jupon, the kirtle under a lady's cotehardie) and every registered
  head / legs / feet / belt item.
* New helper modules, not garments: `garments/cut.py` (clipping the body
  surface along scalar fields, `bodice2`, `skirt2`, slits, bands, splits,
  bow-tie repair, `relayer`), `footwear.py`, `belting.py`, `cover.py`.

**The rim trap** (why `cut.relayer`). `fit.resolve_layers` pushes each vertex
along the normal of the NEAREST point of the layers under it, unbounded. At a
lower layer's rolled edge that normal points down and in: a lady's hem went
6 cm through the floor, a houppelande's collar down the neck, shoes into the
feet. This lane's body/over garments (cotehardie, hauberk, jupon, habit,
sideless surcoat, houppelande) are therefore re-layered in `fit_over` with
`fit.fit`'s own steps -- binding, fit smoothing, skin push, `resolve_layers`,
`reverse_push` -- but the lower layers are handed over WITHOUT the faces of
their rolled edges, and nothing is left below y = 0. The framework's own
kirtle / cote / mantle still layer the old way.

**Seated.** Skirts below the fork take `cut.side_droop` (the sides partly with
the hips, so they droop over the thighs instead of standing out level; round
the shins nothing, or a long skirt lags behind the feet); the hauberk's (and
the jupon's) leg split is sharpened so each half of the slit mail goes with
its own leg. The known flaw stands: the back of a seated skirt still hangs
where a chair seat would be.

**Not built.** Tippets on the lady's cotehardie (a streamer from the elbow,
weighted to the arm, swings through the skirt when the arms come down;
weighted to the body it splays out; it needs a joint of its own). Quilting
channels on the jupon's torso (the torso's LOD vertices are too few and too
irregular; the channels are on its skirt only).

## Heads: hair, beards and head coverings (the heads lane)

Every head item is an ordinary garment module on the framework above --
authored once on the neutral, bound, fitted per soul, one primitive each --
registered from `garments/head_registry.py` (so `garments/__init__.py` only
gains two lines at its end). Shared cutting, not registered: `headkit.py`
(the head's frame, the column profiles, grids, curls, weights), `hairkit.py`
(hair and beards), `coverkit.py` (veils, the coif, hoods).

### How they are cut

The head's frame is measured off the egg cap: crown, front, back, width, the
chin (down the front midline where the egg has fallen back a quarter of its
front half), a centre inside the egg and a vertical axis through it. Heights
are in head units h = 0 at the chin, 1 at the crown, so a hairline or a beard
line reads the same on any head. Each item is a grid of COLUMNS (vertical
half-planes round that axis) sampled along a profile per column between two
heights: HUG (the skull ray-cast from the centre and lifted along its normal:
close hair, the coif, a hood over the head) or FALL (the taut chain over the
body and the garments under it in that half-plane: a bob, long hair, a veil,
a cape, a beard below the chin). Hairlines, fringes, face openings and hems
are smooth functions of the azimuth. Free edges are rolled (`tailor.lip`) or
curled under (`headkit.curl`, a bob's ends).

### Binding, layers, weights

* Bound in `surface` mode to the `head` region (the cap), and to the neck and
  torso for what hangs past it (long hair, a veil's back, a long beard's
  lower half, a liripipe); a hood's shoulder CAPE also to the arms.
* `LAYER = 2.5` for every head item: fitted after the body garments (1) and
  pushed outside them, under an outer layer (3). Head items never layer
  against each other -- they are authored to fit together (a coif and the
  hair below its edge share `coverkit.COIF_EDGE`; a beard worn with a hood
  down is authored over that hood's cape, `over`).
* `LAYER_REACH = 0.03`: the layering push only moves what lies within 3 cm of
  the garment under it (see Framework changes).
* Skin weights: the bound weights, neighbour-averaged over the item's own mesh
  (`headkit.smooth_weights`), with NO arm weight -- except a hood's shoulder
  cape, which follows the upper arms like a sleeve cap (a short cape that did
  not would be cut through by a lowered arm; authored in the rest pose, it is
  checked arms-down and seated).
* The body under an item is dropped by the ordinary hide mask (the egg under
  the hair, the neck under a wimple).

### Extras

* hair and beards: `{"garment": "hair:<style>" | "beard:<style>", "slot":
  "hair" | "beard", "hex", "fabric": "hair", "pattern": "plain", "colour":
  the soul's hair colour words, "style", and the variant flags that apply:
  "balding", "under": "coif", "coils_only", "over": "chaperon"|"cowl", "trim":
  "coif"|"hood"}`. A beard's `hex` is the hair's, always.
* head coverings: `{"garment", "slot": "head", "dye", "hex", "fabric",
  "pattern", "wear"?: "up"|"down", "dye2"/"dye2_hex"?}` (mi-parti as for the
  body garments).
* hair colour hex (`head_plan.HAIR_HEX`): black, dark-brown, brown,
  light-brown, chestnut, auburn, red, fair, flaxen, grey, white; "greying X" =
  X 45% toward grey; `balding` = the horseshoe fringe, grey under 70, white
  from 70.

### What shows (head_plan.py, called from dress.py)

* Under a `veil_wimple`, a `veil`, a `chaperon` or `cowl` worn UP: no hair.
* Under a `coif`: only what shows below its edge (`under: "coif"`: the sides
  and back of a bob, a short fringe of cropped or long hair; nothing of
  shorn, tonsured or braided hair); a beard's sideburns stop at its edge.
* Under a `barbette_fillet`: the coiled braids only (`coils_only`).
* A hood worn DOWN hides nothing on the head; a beard lies on its cape.
* The sample's beards are the game's new beard code's (head_overrides.json):
  Harald full, Baldwin long, Thorstein full (his hair "greying fair", as that
  code names it; his sheet says grey), Odo and Vali clean-shaven.

### As built (triangles; vertices in out/garments/*.npz meta)

| item | variants | triangles |
|---|---|---|
| `hair:shorn` | full / `balding` | 840 / 490 |
| `hair:cropped` | full / `balding` / `under: coif` | 840 / 490 / 552 |
| `hair:rolled_bob` | full / `under: coif` | 1,160 / 552 |
| `hair:tonsure` | | 800 |
| `hair:long_loose` | full / `under: coif` | 1,452 / 552 |
| `hair:braids_coiled` | full / `coils_only` | 1,068 / 384 |
| `beard:moustache` | | 206 |
| `beard:short_beard`, `pointed_beard`, `forked_beard`, `full_beard` | (+ `over`, `trim`) | 424 each |
| `beard:long_beard` | (+ `over`, `trim`) | 500 |
| `veil_wimple` | | 1,424 |
| `veil` | | 1,240 |
| `coif` | | 924 |
| `chaperon` | `wear: up` / `down` | 1,436 / 1,318 |
| `cowl` | `wear: up` / `down` | 1,286 / 1,168 |
| `barbette_fillet` | | 648 |

### Framework changes (additive, old behaviour by default)

* `base.binding_key`: ":" in an id becomes "_" in the file name
  (`hair:rolled_bob` -> `hair_rolled_bob.npz`): ":" is not a legal Windows
  file name character (NTFS reads it as an alternate data stream).
* `fit.resolve_layers(..., reach=0.25)`: the old hard-coded 0.25 m is now a
  parameter, and `fit()` passes a module's optional `LAYER_REACH`. Without
  it, hair over a crown is ~10 cm from a tunic's neckline and was thrown up to
  9 cm about by the rolled neckline's normals.
* `dress.py`: `head_plan.add_head(...)` after `plan_outfit` (two lines and an
  import).

### Proofs and previews

`python head_proofs.py items` fits every head look on all eight bodies over
that soul's own torso garment (`out/proof_head_<look>_<cid>.glb`), reports
triangles and any vertex inside the body (`out/preview/head_proofs.json`),
and renders arms-down (front, side, back, three-quarter-high, top) and seated
(side, three-quarter-high): `out/preview/head_<look>_<pose>_<view>.png`.
`head_proofs.py beards`: the six beards on one head,
`out/preview/beards_on_one_head_<view>.png`. `head_proofs.py dressed`: the
dressed souls' heads, `out/preview/dressed_heads_<pose>_<view>.png`.

### Known limits

* The face opening of a hood worn up stands a few mm off the egg; at a
  glancing angle the inside of the hood shows as a dark crescent.
* A tunic's rolled neckline can still show through a hood's cape or a veil's
  hem as a speck on a body whose neckline differs most from the neutral's
  (seen on one body in eight).
* On the faceless egg a full or long beard with hair of the same colour
  leaves only the face oval bare: it reads as a beard from above and at three
  quarters, as a mask straight on.
* A hood's rolled collar (worn down) dips up to 7 mm into the side of the
  neck on the two women's bodies, under the roll itself.
* Under a hood worn up, a beard shows only in the face opening (the hood's
  front falls from the chin over the rest of it).
* A long beard worn with an outer garment of LAYER 3 that has a high collar
  (none built here) would push that collar out over the beard.

## The ship-mesh bake (appended; `out/ship_bake/`)

The same contract on the SHIP body (`ship/`: one 8,688-triangle closed skin
with a real head, `ship_V = M @ full_V`). Nothing above changes: same 21
joints in the same order (Anny's shared reference orientation at each body's
own joint positions, from the full-mesh rest model), same COLOR_0 channels,
same primitive extras, same file names -- in their own folder, so the
September files in `out/` stay as they were.

    python ship/bake_ship.py        # bodies + poses.json, dress.py, dress_clothes.py -> out/ship_bake/
    python ship/render_ship.py      # previews -> out/ship_bake/preview/

* **Per body: 4,346 vertices, 8,688 triangles** (no egg cap; the head is the
  ship's). File extras add `"mesh": "ship"`.
* The dressing scripts run unchanged with `MANNEQUIN_OUT=out/ship_bake`
  (`common.OUT`, `garments/base.OUT`); every garment is re-authored on the
  neutral SHIP body and bound to it. `bodies_cache.npz` there also carries
  `head_idx`, `head_landmarks` (vertex ids: menton, glabella, back of skull,
  ears) and `mesh: "ship"`, which switch on the ship-only steps below; a
  cache without them (the September one) takes none of them.
* Ship-only fitting steps (opt-in by `Body.mesh`): smoothing pass counts
  scaled to the finer mesh (`Body.smooth_scale`), `fit.tension` (cloth spans
  hollows, never follows them in; LAYER >= 1), `fit.drape_front` (a bodice
  hangs from the bust or a heavy chest instead of tucking under it), and the
  lower layers handed to the framework's own layering without their rolled
  edges (the rim trap threw the cote's flank in by 3 cm on the ship).
  Footwear is cut from the same neutral on Anny's toe-less LOD
  (`lod_neutral.npz`; the ship has separate toes), split once, and bound to
  the ship.
* Head coverings: `headkit.Head` measures the real head from the landmark
  vertices (h = 0 at the menton, 1 at the crown, the front at the brow, not
  the nose tip); hoods get room over the ears. Hair and beards stay off.
* `MANNEQUIN_RAYS=warp` (set by both scripts) runs `ao.ray_hits` and
  `garments.base.closest_points` on NVIDIA Warp's BVH (`warp_rays.py`), same
  answers; the brute-force CPU versions took minutes per figure on this mesh.
* Garments cut from the body's own surface are ~2.8x denser than on the LOD
  (a cote 3.8k triangles, was 1.2-1.4k); see the per-soul counts in
  `out/ship_bake/souls.json`.

## Carved hair, beards and the painted face (appended; ship bake only)

On the ship bake (`headkit.ship_head()` present) hair and beards are ON again
(`head_plan.SHOW_HAIR = None` = by the bake; the September egg keeps them off).
They are carved masses, not shells: `garments/hairmass.py` (a grid of columns
with deep lock grooves, S-swung for wavy, knobbed for curly, lock tips, edges
curled back to the skin), `lockkit.py` (long hair: a parted cap plus heavy
tapering locks -- two framing the face onto the chest, five down the back),
`plaitkit.py` (plaits as chains of slanted lobes), `beardkit.py` (moustache +
beard on the real jaw; the cheekbones and the lips stay bare).
Look sheets: `python head_look.py` (after `ship/bake_ship.py`) ->
`out/ship_bake/preview/look_*.png`.

* New ids: `hair:bowl`, `hair:plait`, `hair:plaits`, `beard:braided_beard`,
  `face_paint`. New params: `tex` (wavy | curly) on cropped, bowl, tonsure,
  rolled_bob, long_loose and the short/full/long beards; `len` (shoulder) on
  rolled_bob and (waist) on long_loose. Hair extras gain `len` / `tex` where set.
* Fit: every hair and beard module has `fit_over = hairmass.refit` -- it takes
  `fit.tension` back out (it filled the grooves) and clears skin and lower
  layers again without their rolled edges. It uses `fit.tension`,
  `post_smooth`, `resolve_layers`, `reverse_push`, `SKIN_GAP`, `LAYER_GAP`,
  `_boundary_distance` and the `fit_over` hook; a framework without them is
  left as it fitted (a message is printed).
* `face_paint` (off by default; `head_plan.FACE_PAINT = "almond" | "lid" |
  "icon"` or env `MANNEQUIN_FACE_PAINT`): one primitive, `extras.part:
  "face_paint"`, dark `hex`, `OPAQUE = False` (hides no skin), bound in surface
  mode to the head's own triangles 0.7 mm proud and re-applied exactly by its
  post_fit (no skin or layer push), weights head only. 76-104 triangles.
* Hoods worn UP still show dark specks (the jaw and a tunic's neckline through
  the cape and sides on bodies unlike the neutral). On the ship bake
  `head_plan.HOODS_UP_AS_DOWN` wears them thrown back (`head_plan` note
  `hood_up_worn_down`); none of the eight rolled one up.
* **Lane H (finishing the hair).** Long loose hair is ONE carved mass
  (`garments/longkit.py`, replacing `lockkit`'s separate locks): the
  shoulder bob over the head, then below the ear every column hangs in a
  vertical slab -- a grooved back panel (half-width 0.60-0.70 x the shoulder
  joint's x, never on the arms) and a thick hank each side lying on the
  chest by the neck; ends a row of blunt points, edges curled under. It is
  cut over the UNDER garments as the fit leaves them
  (`coverkit.under_points_fitted`: hung and spanned, a cote's back stands up
  to 3 cm further out than its binding) and, through new param `on`
  (`head_plan.HAIR_ON`: fur_collar, fur_mantle, plate), over the wardrobe
  pieces it lies on. Curly hair (bob and long) is a lattice of separate
  6-sided knob domes on a plain base (`garments/knobkit.py`, 18 triangles a
  knob). Under a coif the bob and long hair are their own carved mass, thin
  inside the coif, with what it covers left out (`hairmass.fall_under_coif`,
  `longkit.under_coif`); the coif falls straight behind the ears (over the
  hair) on the ship bake. New: `hair:crown_braid`; param `ribbon` on
  `hair:plait`, `hair:plaits`, `hair:crown_braid` (every third lobe TRIM,
  extras `ribbon`, `trim_hex`). `head_look.py` sheets gain `bodies`,
  `collars`, `coif`; its rows no longer shadow each other (the "grey patch"
  on a veil's crown was the row above's shadow).
## How cloth behaves (appended; the people-look Lane A)

Framework additions -- a garment module that uses none of them behaves as
before, except the two fixes marked *all garments*.

* **Trim and lining (contract).** `tailor.Mesh` carries a per-vertex `trim`
  flag, saved in the binding (`trim`, float; absent = 0). `dress.assemble`
  writes COLOR_0.B = **0.5** on those vertices (when the part's extras carry
  `trim_hex`), 1 on the rest of a garment, 0 on the body. Body, over and outer
  garments carry `extras.trim_hex` and `extras.lining_hex`
  (`dress.trim_colours`): a rolled `trim` names the band (ermine, vair, fur,
  gilt; an embroidered hem is gold, or crimson on gold-ish cloth); otherwise
  rank decides -- royal/noble a gilt band, officer/merchant/martial a
  contrasting dye, everyone else a darker band of the garment's own cloth.
  Lining: fur-lined where the trim is a fur, a contrasting tier-2/3 dye for
  nobles, else the cloth's own colour darker. Trim stays in the garment's own
  primitive. `extras_for(..., station=)` takes the soul's station.
* **Carved edges** (`tailor.edge_band`): a free edge carries on PAST its cut
  as a raised band -- step up, band, rounded outer edge, turned under -- all
  four rings TRIM unless `trim=False` (the hauberk's mail). Every band vertex
  binds and is pinned like the edge vertex it grows from (`rim_src`). It
  replaces `tailor.lip` on every garment of this lane; floor and knee hems
  are raised by the band's width so the bottom stays where it was.
* **Hanging, not clinging** (`fit.hang`, ship mesh, via
  `fit.shape_on_body`, which `fit.fit` and `cut.relayer` both call; replaces
  `drape_front`). The torso part of a body/over/outer garment between the
  hip line and the armpits becomes its own envelope: each ring its plan
  convex hull, each azimuth the taut chain from the armpit line down to the
  module's `cinch(body)` (waist or belt height), then falling from the widest
  ring below it. Relaxed onto the envelope 40 times so the underside of a bust
  or belly spreads down the hung surface instead of folding (the flaps under
  the bust). Optional `GATHERS = (count, metres)`: soft ridges above and below
  the belt (cote, habit, houppelande).
* **Carved pleats** (`cut.skirt2(..., pleats=dict(n, seed, sharp))`,
  `cut.pleat_profile`): n pleats of uneven width and depth (deterministic from
  the garment id), each a broad round ridge between sharp V grooves, from
  nothing at the hip line to full depth at the hem; a column on every groove
  (`cut.pleat_column_azimuths`). Kirtle 8 soft, cote 7/9, man's cotehardie 10,
  habit 8 broad, lady's cotehardie and sideless surcoat 12 deep, houppelande
  14 organ pipes, mantle 11.
* **Sleeves that fall** (`cut.arm_gravity`, `cut.falling_sleeve`,
  `cut.sleeve_mouth`): which way is down for each arm vertex in the
  arms-down pose, carried back to the bind pose; a loose sleeve's fullness
  sits on that side and grows toward the wrist, and its mouth carries on past
  the wrist, longest on that side (cote/cotehardie `wide`, habit,
  houppelande). Tight sleeves stay tight.
* *All garments*: `fit.resolve_layers` only pushes where the cloth is off the
  under-layer ALONG its normal (|sd| >= 0.6 d, or within 2 x gap): a nearest
  point far to one side (the hose's top 20 cm below a belly) threw the
  hauberk's and jupon's bellies out by 5 cm.
* The houppelande's standing collar drops and opens at the front (it came
  up through the chin: the dark notch and the 13 mm poke there).
* `blender_render.py` previews trim (B in 0.3-0.75) and lining (back faces).

## Relaxed standing is the rest pose (appended; ship bake, the shoulders lane)

The ship bake's bind pose is now RELAXED STANDING: arms hanging a hand's
breadth from the flanks, elbows soft, palms turned to the thighs. The old
A-pose bind is one switch away:

    python ship/bake_ship.py                            # default: relaxed standing
    MANNEQUIN_REST=apose python ship/bake_ship.py      # the A-pose rest, for comparison

(`ship/relaxed.py`. The September bake -- `bodies.py`, `dress.py`,
`dress_clothes.py` with no flags -- is untouched: everything below is gated on
the ship mesh, a `rest_pose.json` in the bake folder, or the body file's
`rest` extra.)

Why: the game rig has ONE joint at the shoulder; lowering an A-pose bind ~35
degrees by linear blend skinning flattened the deltoid and dragged the
shoulder line, and garments authored arms-out crumpled at the sleeve head.

* **The pose.** poses.py's `arms_down` (aim solve on the neutral's A-pose
  frames) plus the viewer's `stand` deltas WITHOUT its 10-degree draw-in of
  the upper arms (`relaxed.BIND_DELTA`): hanging straight down, the forearms
  and hands of the heavy bodies, the child and the neutral passed into the
  hips; at 9 degrees out only the armpit fold closes. `stand` is therefore the
  bind plus 10 degrees of adduction at each upper arm (measured 10.0).
* **How a body is posed.** Anny's own default rig on the full mesh (its face
  bones folded into `head`; 102 bones), every Anny bone taking the world
  rotation of the game joint it folds into, the acromion bone `shoulder01`
  taking 12% of the upper arm's swing (more narrowed the shoulders: 40% plus
  12% on the clavicle cost 3 cm between the joints), dual-quaternion skinning
  with Anny's artist weights; then `ship_V = M @ posed_full_V`. Joints sit at
  the posed Anny bone heads; each frame = (its bone's world rotation) x
  (Anny's shared reference orientation), the same rotations for every body,
  so **the rest LOCAL rotations are still identical on every body** and one
  table poses them all.
* **Skin weights** are unchanged (the ship's own, M @ Anny's dense weights).
* **poses.json.** `rest` = the new bind. `arms_down` and `seated` are
  re-expressed so EVERY joint keeps the A-pose bake's world orientation
  (`relaxed.relaxed_tables`, via `out/ship_bake/rest_pose.json`): the viewer's
  `base * delta` gives the same world pose as before for every pose it has --
  stand, glide, sit, kneel, bow, gesture, arms_down, seated: 0.000 degrees on
  every joint (`ship/shoulder_check.py`). New table `a_pose`: the old rest,
  arms out (AO is baked there, below). The game viewer needs no change. The
  clavicles are not rotated.
* **Axes at rest.** The arm joints' local axes now point where the turned
  bones point; the axis table above describes them on the A-pose rest.
  Deltas post-multiplied on `arms_down` / `seated` (what the viewer does) mean
  exactly what they meant before.
* **File extras** add `"rest": "relaxed_standing"` (or `"a_pose"`).
* **AO** (COLOR_0.G) is baked with the figure posed into `a_pose`
  (`ao.bake_ao_parts`, `ao.ao_pose`; the bare body from its A-pose mesh):
  occlusion between parts that move apart -- a hanging hand and the skirt
  beside it -- must not be baked into either (the hands came out black).
* **Garments** are authored on the relaxed neutral as before (sleeves are now
  authored hanging; `cut.arm_gravity` / `falling_sleeve` / `sleeve_mouth` and
  the gown's hanging sleeve read the pose table and needed no change). Three
  steps for the hanging arm, each a no-op on an A-pose rest:
  * `fit.arm_wall` (after `fit_over`): a torso garment's cloth (LAYER 1-2.9,
    slot body/over, under 30% arm weight) is held inside the hanging upper arm
    from just under the armpit to the elbow, and -- cloth ON the body only --
    inside the forearm; the gap leaves room for the sleeves under it. Without
    it a loose tunic's flank was lifted through the arm, rose outside the
    sleeve in lumps, and its containment test cut holes in the shirt sleeve.
  * `fit.hide_mask(..., body_skin, follow)` (`fit.hide_kwargs`): forearm and
    hand skin is hidden only by cloth sharing half its skin weight; the
    hanging hands lie against skirts and girdles at the hips and were dropped.
  * `overtunic`: below the armpit the armhole line comes in from 0.62 to 0.32
    arm weight (the 0.62 line ran on down the inside of the hanging arm).

## Tailored shoulders and a clean armpit (appended; ship bake, Lane T)

Everything here is ship-mesh / relaxed-rest only (gated on `Body.mesh`,
`cut.arms_hang`); the September LOD bake and an A-pose rest behave as before.

* **The body's armpit no longer closes through itself** (`relaxed.open_armpits`,
  called by `bake_ship.py` in relaxed mode). In the relaxed bind the inner arm
  lay up to 1.2 cm INSIDE the flank (62 crossing arm/torso triangle pairs on
  the neutral, 8-16 cm under the shoulder joints; still 24 with the arms held
  7 degrees further out). Arm skin within 5 cm of the torso's (and torso skin
  within 5 cm of the arm's), below the shoulder joints, is moved out of the
  other along its normal, half each, 3 mm apart, eased over 3 rings.
  Crossings now 0 on 7 of 9 bodies (King Harald 24, Svanhild 182: arm against
  a heavy flank/bust); shoulder breadth unchanged (`ship/tailor_measure.py`).
* **The armpit crease** (`cut.crease_weight`): body skin facing the other
  part (arm vs torso) across a gap under 1.5-4 cm. Every bodice cutter
  (`cut.bodice2`, `wkit.bodice`, `tailor.bodice`) lays the cloth there at
  `CREASE_EASE` (5 mm) and smooths it with weight 1 - crease;
  `fit.tension` does not fill it; `fit.hang` and `wkit.hang_torso`'s calming
  fade out within 4 cm of the arm (`fit.arm_fade`).
* **Each cloth clears its own skin / layer** (`fit.skin_clear`,
  `fit.layer_clear`, `cut.push_own`): torso cloth (arm weight < 0.3) is pushed
  off non-arm skin, sleeve cloth (> 0.7) off arm skin; reverse_push likewise,
  its total lift capped at 1 cm (1.5 cm between layers). Used by `fit.fit`,
  `cut.relayer`, `wkit.clear_under`. `fit.reverse_push` gains `face_ok`.
* **The arm wall** pushes along the arm skin's own normal (nearest exit), not
  straight in along x (which dragged the front armpit fold 7-9 cm and folded
  it). `ARM_WALL_STAND` (env `TAILOR_WALL_STAND=1`) also walls against the
  arm in `stand`: tried, left off (a dark slot between sleeve and bodice).
* **The shoulder** (`fit.tailor_shoulders`, the last step of
  `fit.shape_on_body`, for body/over/outer garments with a bodice; a module
  may set `TAILOR = False`, `POINT = False`, `SEAM = False`):
  1. `shoulder_rest`: cloth over skin that faces up (the top of the
     shoulders) lies `SHOULDER_REST` (7 mm) off it, + 9 mm per LAYER above 1;
  2. `sleeve_fall`: round the upper arm, each azimuth's radius about the arm
     axis is a running maximum from the shoulder to the elbow (outer half
     only, at most 1.6 cm): the sleeve falls straight from the deltoid;
  3. `shoulder_point`: in 1.5 cm slices front to back, the corner where the
     cloth's top line meets the sleeve's wall is filled out (never in) to a
     rounded rectangle, radius 2 cm, power 2.8, at most 9 mm (sleeveless
     garments untouched);
  4. `seam_final` (end of `fit.fit`, LAYER 1 only): the armscye seam sunk
     5 mm (never closer than 2 mm to the skin) on the vertex line
     `cut.armscye_split` cuts along the arm's 0.5 weight line (+~2% triangles
     on a sleeved bodice).
* **Necklines** sit at the base of the neck: neck-weight cut cote 0.3 -> 0.42
  (`cote.NECK_CUT`), shirt 0.27 -> 0.37, placket tunic 0.25 -> 0.35, man's
  cotehardie 0.25 -> 0.36. (The habit's was raised too and put the cross
  pendant's cord, laid over the cowl's cape, into the air: left at 0.3; the
  cowl covers it.)
* **Plate**: the pauldrons are gridded (`plate._pauldron`): 16 columns cast
  onto the smoothed shell from inside the shoulder about an axis leaning
  0.6 out per 1 up; the cop and three lames (`PLATE_ROWS`), each rising to a
  proud lower edge and stepping down to the next on a repeated row (a wall,
  not a slope), the last edge rolled. Cut from the body and carved, the
  lames could not show: the 5 cm lift spread the shell's vertices 5 cm apart.
* `ship/tailor_sheets.py` builds and renders the before/after sheets
  (`bodies` bakes the shoulder test men: one 176 cm man with only
  `shoulders` changed); `tailor_measure.py`, `tailor_xings.py`,
  `tailor_profile.py`, `tailor_debug.py`, `tailor_bind_test.py`,
  `tailor_close.py` are the measuring tools.

## Cloth helper joints (appended; the wardrobe bake -- how cloth MOVES)

Cloth is skinned, not simulated, and skinned to the legs it failed in motion:
a floor-length hem followed the shins (it flipped up behind and showed its
lining at every step, and dragged like a train), a kneeling skirt lay along
the shins as a slab, a cloak's lower half split and wrapped round the legs.
So in `out/ship_wardrobe/` (and whatever else `ship/dress_wardrobe.assemble`
writes: the catalogue, the Fit Studio's figures) **hanging cloth takes no leg
weight at all**. The REST SHAPE is untouched; only what the cloth follows
changed. `garments/motion.py` (bake), `game/src/dev/mannequinview/mqCloth.ts`
(player), `anim/cloth_rest_check.py` (the proof), `anim/cloth_sheets.py` (the
before / after sheets).

### The joints

| # | joint | parent | carries |
|---|---|---|---|
| 21 / 23 | `skirt_thigh.L/.R` | `thigh.L/.R` | hanging cloth from the hips to the knee line: what was weighted to that thigh |
| 22 / 24 | `skirt_shin.L/.R` | `shin.L/.R` | hanging cloth below the knee line: what was weighted to that shin |
| 25 | `cloak` | `hips` | the lower half of a cloak (`mantle`, `fur_mantle`): what was weighted to any leg joint, and with it the seat's share of the hips |

* Appended AFTER the 21 body joints, parent before child as always. A dressed
  file has **21** joints (nothing it wears hangs below the fork), **25** (the
  four skirt helpers, always all four) or **26** (a cloak is worn: `cloak`
  last). `body_*.glb` stay at 21. JOINTS_0 is still UNSIGNED_BYTE, at most 4
  influences, summing to 1.
* **Each helper is a child of the body joint it stands in for, with an
  identity local transform**: its rest world transform, and so its inverse
  bind matrix, is its parent's. Hence (a) the bind pose skins to exactly the
  rest shape, and (b) **a consumer that never drives the helpers gets exactly
  the motion there was before them** (every Python poser here --
  `glb.pose_worlds`, `preview.posed_static`, the AO bake -- is such a
  consumer and needed no change).
* **The body is untouched**: its 21 joints, their order and frames, the body
  primitive's JOINTS_0 / WEIGHTS_0, `poses.json`, every clip (`sovereign-clip-1`
  names 21 joints; a helper is never keyed).

### The weights (`motion.apply`, the last step of `assemble`)

After the fit, the hide mask, the cover drop, the merge and the AO bake --
nothing there sees it -- every garment part except what is ON the legs or the
head (slots legs, feet, head, hair, beard, face: hose, boots, shoes stay with
the real legs) has its leg weights RENAMED: `thigh.S -> skirt_thigh.S`,
`shin.S -> skirt_shin.S`, the weight values as they were (checked: 0.0 error).
A cloak instead gives ALL its leg weight, and the hips' share that came with
it (`hips * min(1, legs / 0.6)`), to `cloak`. Skirts, tunic tails, the
hauberk's and jupon's skirts, a shirt under a tunic, belt ends, a girdle's
hanging end and a pouch all end up on the same four joints, so layers and
what hangs on them move together. The bindings on disk
(`out/ship_bake/garments/*.npz`) still store leg weights: the hand-over is
made on the fitted parts, like `sleeves_to_arms`.

### File extras: `cloth`

What the rule needs to know about THIS figure's cloth, measured at rest (m):

    "cloth": {"version": 1,
              "foot":  {"toe": 0.187, "heel": 0.046},     // toe tip / back of heel from the ankle joint, level
              "skirt": {"front": 0.036, "back": 0.2, "side": 0.009},
              "cloak": {"hem": 0.638, "clear": [[0.380, 0.201], [0.598, 0.216]]}}

`skirt` (only with a hem near the floor): how far the tightest long skirt's
hem stands off the toes, the heels and the outside of the feet -- the play
the feet have before they must push it. `cloak`: its hem's depth below the
hips joint, and [depth below the hips, clearance behind the legs] at the knee
and at the hem. Absent keys have defaults in the player.

### The rule (the player's duty; `mqCloth.ts ClothRig.update`)

Every frame, after the body's joints are posed: a pure function of the pose
(no state, no lag, no simulation), computed in the skeleton's own space (this
contract's frame; the floor is y = 0 under `root` for a figure driven by a
clip). Each helper gets a 3 x 3 matrix B and a pivot; cloth it carries goes
from its rest place p to `pivot_now + B (p - pivot_rest)`. With "hang" = how
the bone hung at rest, turned by the hips' heading (the twist of the hips'
turn about the vertical):

* **`skirt_thigh`** (pivot: the hip socket). The axis goes with the thigh's
  SWING, never its twist. The cross-sections turn with it only in part
  (`level` 0.35) while the thigh strides -- they stay near level and slide
  along the thigh, let out by 1 / cos of the slant, so a knee-length hem tips
  up less over a lifted thigh -- and wholly from about 75 degrees (a lap: the
  seat is what it was). A thigh lying near the floor presses the skirt low.
* **`skirt_shin`** (pivot: the knee). It HANGS from the knee line as it hung
  at rest and never follows the shin's tilt. (1) A knee coming down GATHERS it
  (it shortens along its axis, to 0.72 at most): a curtsey. (2) With less room
  than that it is laid over toward the real shin, by the least angle that
  keeps its end off the floor, and pressed low (0.42 of its depth): a kneel,
  a body on the ground. (3) The foot -- ankle, toe tip, heel -- PUSHES the hem
  once it has used up the play `cloth.skirt` gives it: a horizontal SHEAR
  growing from the knee line to the hem, so the hem slides along the floor
  and stays level; it cannot flip up. (4) A lifted thigh moves it forward by
  what its thick end gains over the knee (up to ~2 cm).
* **`cloak`** (pivot: the hips joint). Hangs from where the hips are, turned
  by their heading only, never with the legs or the trunk's lean. A knee or a
  heel coming back through it (beyond `cloth.cloak.clear`, and no lower than
  its hem) pushes it back: a shear from the hips down. Kneeling, it drapes
  back over the calves and feet.

**The matrices are not rigid** (shear, uneven scale): a helper's local
transform is `inverse(parent world now) . D . (parent world at rest)` with D
the map above -- a glTF node `matrix`, not a TRS. In Babylon the helper bones
are unlinked from their TransformNodes and given that local matrix directly
(`ClothRig.put`). The viewer's `?cloth=0` leaves the helpers rigid with the
legs (the old motion, on the same file); `?clothset=key:value,...` sets the
rule's numbers (`mqCloth.ts CLOTH`).

The rule knows no furniture: a seated cloak hangs straight down behind the
sitter, through the back edge of a seat and into the floor.

### What this invalidates, and what it does not

* **Changed**: the dressed wardrobe GLBs (4-5 more joints, hanging cloth
  re-jointed: 12,033 of 93,594 vertices on the eight; file extras `cloth`).
  Anything that assumed exactly 21 joints in a DRESSED file: the viewer's
  contract check now accepts 21 | 25 | 26 and names the helpers
  (`mqFigure.ts checkContract`; `view/render_all.mjs` logs its findings).
  A player must run the rule, or cloth moves as before.
* **Not changed**: the rest shape (the eight, before against after:
  POSITION, NORMAL, COLOR_0 and indices of every primitive identical to the
  bit; the bind pose skinned through the new skin moves no vertex;
  `python -I anim/cloth_rest_check.py`), the fit and `fit_tweaks.json`,
  `fitstudio/regress.py` fingerprints (they hash positions), every binding on
  disk, the body rig and skin, `poses.json`, the clips.
* **Not converted**: `dress.py` / `dress_clothes.py` (`out/ship_bake/dressed_*`
  and `proof_*`, the September `out/`) do not call `motion.apply`: 21 joints,
  cloth on the legs, as before. Extra bodies baked for the Fit Studio before
  this (`out/studio_bake/`) keep the old skin until re-baked.

## The 2026-11-14 pieces (29 modules by Carbon, integrated)

Registered: the twelve head pieces in `garments/head_registry.py`, the seventeen others in
`garments/wardrobe_registry.py` (built by `wkit.wbuild`). Triangles are per piece; `gamemap/new_pieces_check.py`
is the tracked test list (every piece on a man, a woman, a child and the heaviest body: bound, fitted,
assembled, bounding box printed against its landmark; `table` counts hair vertices outside each head piece).

| group | pieces (triangles) |
|---|---|
| hats | `bycocket` 646, `feather_hat` 622 (feather = TRIM), `straw_hat` 608, `kam_hat` 612 (fur band = TRIM) |
| clerical | `mitre` 580 (gilt bands = TRIM), `priests_cap` 442, `kippah` 364, `turban` 656, `soroka` 608 (embroidered border = TRIM) |
| helms (steel) | `bascinet` 594 (aventail = TRIM, painted mail-grey), `kettle_hat` 504, `great_helm` 660 (cross = TRIM, darker steel) |
| blades (belt, 2.6) | `rondel_dagger` 428, `ballock_dagger` 528, `baselard` 344, `seax` 344, `eating_knife` 292 (hilt = TRIM) |
| hanging | neck (2.85): `thor_hammer` 544, `slavic_lunnitsa` 584, `holy_medallion` 688; chest pin `pilgrim_badge` 416; belt (2.6): `paternoster` 648, `pomander` 588, `chatelaine_keys` 684 |
| cloth | `linen_apron` 552, `work_apron` 576, `poneva` 616 (all `over`, layer 2); `lunar_mantlet` 656 (`outer`, 3); `baldric` 616 (`belt`, 2.5) |

* **Hair under headwear** (`head_plan.py`, the user's condition: hair never clips through a head piece).
  Shells hide the hair (`great_helm`, `bascinet`, `soroka`, `turban`: nothing is built). `kettle_hat`,
  `priests_cap` and the four brimmed hats take the coif's `under` variant for cropped / bob / long hair (thin over
  the skull, the style's own from under the edge); braids, plaits and tonsure are hidden under them. The `mitre`
  does the same but hides long loose hair (its back lappets hang over the hair's fall). The `kippah` keeps the hair
  and is authored lifted by the hair's thickness (`hair_mm` param, `KIPPAH_LIFT_MM`): on the bare skull it sat
  8 mm inside cropped hair. Beards: the great helm hides it; the bascinet trims the sideburns like a coif.
  Measured on five hair styles in `new_pieces_check.py table`: 0 hair vertices outside any piece.
* **Adapter** (`gamemap/adapter.py`): head ranks (helms 9, mitre 8, hats 7) beat a coif or wimple worn under them;
  neck-hung jewels are one row (`neck`), belt-hung things one row (`hang`), the pilgrim badge its own (`badge`); the
  baldric is the girdle row; an apron at layer 2 over a layer-2 body garment takes its layer.
* **Daggers and the baldric**: the daggers' belt anchor skips the baldric (a belt-slot part that runs up the chest
  carried the dagger to the collarbone).
* **Known limits**: the viewer's `plate` fabric shares the mail ring texture, so steel helms read as ringed steel
  and the bascinet's aventail differs by tint only; a kneeling or bowing figure is not tested for the rigidly
  head-bound hats' brims against the shoulders.

## Wardrobe variety, lane P1: the hats (2026-12-10)

All head-slot, LAYER 2.5, head-bound rigid like the bycocket (`fit_over = hairmass.refit`), ~14 mm off the skull at a
brow band (`BAND_H`), classified in `head_plan` in BOTH `HAIR_UNDER_EDGE` and `HAIR_UNDER_BAND`: every style's own
hair is built and cut inside the crown. Shared kit `garments/round_cap.py` (not registered): `lathe`, `roll_rows`,
`brim_rows`, `cuff_profile`, `fur_lobes`, and bycocket's own skull frame re-used as it stands.

| id | what it is | triangles | known limits |
|---|---|---|---|
| `felt_cap` | close round fulled-felt cap, the edge rolled into a fat ~10 mm brim (any sex, children up) | 630 | one shape; no tilt |
| `doctors_cap` | the pileus: the same close cap, slimmer roll, a short stalk ending in a knob at the crown | 990 | -- |
| `pilgrim_hat` | low round crown, broad solid brim flat at the sides and behind, turned up in front | 828 | the brim is rigid (no droop on a stoop or a kneel) |
| `beaver_hat` | tall tapering flat-topped crown, a carved hat-band step, narrow brim rolled up all round; undyed beaver brown (`adapter.HEAD_FIXED_HEX`) | 1056 | the hat-band is relief only (same paint as the crown) |
| `fur_hat` | domed cloth crown (the dye) in a deep turned-up fur brim (TRIM, 13 carved lumps); the brim takes the instance's fur trim, else fur brown (`adapter.HEAD_FUR_TRIM`) | 1053 | -- |
| `cap_of_estate` | crimson-velvet crown swelling out of a deep ermine brim (TRIM; miniver if the instance says so) and drawn up behind into a soft point | 1240 | the point is soft, not a liripipe |
| `ermine_tails` | the cap of estate's black ermine tails: 22 carved spade-shaped lumps in two staggered rows, its own part painted black (a part takes only two paints). Never mapped: `head_plan.HEAD_EXTRA_PARTS` adds it with the cap | 1056 | follows the cap by its own fit (both head-rigid) |

Game map: `felt_cap`, `doctors_cap`, `pilgrim_hat`, `beaver_hat`, `fur_hat`, `cap_of_estate` each to the piece of
the same name, no params (head-piece params do not reach a head module: only `wear` and the kippah's `hair_mm` do).
## Soft head coverings and the crespine (appended 2026-12-10, wardrobe variety lane P2)

All six are `head` slot, layer 2.5, bound to the head (and the cloth below it to the neck and torso), and all six
HIDE the hair (`head_plan.HAIR_HIDDEN_BY`). Shared helpers in `garments/softkit.py` (the soroka-style
`keep_carving` fit, `rigid_map` -- the kettle hat's post-fit -- for parts that must not bend, `bead_row`, `lip_loop`).

| id | what | triangles | known limits |
|---|---|---|---|
| `kerchief` | the folded linen coverchief, gathered to a knot at the nape, its point hanging behind | 1,318 | hides the hair: worn the coif's way (hair below its edge) the table measured 59-173 hair vertices outside, as the coif itself does on that metric |
| `khimar` | the long head-veil wrapped close round the face and throat, a fold across the throat to one shoulder, soft folds over the shoulders, deep behind | 2,660 | one drape over the bust on the heaviest body (no front gathers) |
| `goffered_veil` | `coverkit.veil_sheet` with four stacked rows of crimped (goffered) frills round the face | 3,512 | `veil.py` untouched; the frills are a carved crimp, not separate layers of cloth |
| `mail_coif` | the hood of mail over head, throat and shoulders (MAP: fabric `mail`, `#8d9399`) | 2,356 | hides hair AND beard (`BEARD_HIDDEN_BY`); youth/adult only -- on a child's narrow shoulders the cape pokes; stays on UNDER a `kettle_hat`, `bascinet` or `great_helm` (below) |
| `boqta` | the Mongol married noblewoman's tall headdress: a close cap, a 34 cm faceted column flaring to a flat top, gilt bands (TRIM), a plume | 1,770 | the column, its bands and the plume are rigid (`softkit.rigid_map`, head joint only); its plume stands ~50 cm over the crown, so `new_pieces_check.placement` gives it its own `tall_head` range |
| `jewelled_crespine` | SHOP-ONLY: gold-net cauls at each temple (the templers) set with pearls (TRIM), a carved gold-net caul over the crown, a jewelled fillet of bosses and pearls over the brow | 2,712 | always painted gold whatever the dye (`adapter.HEAD_FIXED`, fabric `gilt`); templers and fillet rigid |

* **The mail coif under a helm** (`gamemap/adapter.py HEAD_UNDER_KEPT`, `head_plan.plan_head`,
  `ship/dress_wardrobe.HEAD_UNDER_FIRST`): the adapter normally draws ONE head covering (an arming cap under a helm
  is dropped). The mail coif is the one exception: worn in `head_under` beneath a kettle hat, bascinet or great helm
  it is drawn too, fitted first, and the helm and its aventail clear it. Checked on the man under all three.
* **`coverkit.hood_paths(..., leave=None)`**: a new optional argument (default unchanged) so the mail coif can lie
  closer at the nape than a cloth hood; with the hood's own lift the great helm's back poked through.
## The fancy torso pieces (wardrobe variety lane P4, 2026-12-10)
Registered in `garments/wardrobe_registry.py` (built by `wkit.wbuild`), mapped in `gamemap/garment_map.py` (lane P4
block); checked by `gamemap/new_pieces_check.py` (outfits 12-16, `sheet_p4`). Three are SHOP-ONLY (priced 3x).
Buttons are carved knobs in the TRIM colour (gilt when trimmed), seated on the fitted cloth by face barycentrics
(`buttoned_gown.seat_buttons`) and skinned with the face they sit on.

| id | what | triangles | known limits |
|---|---|---|---|
| `pigeon_pourpoint` (body, 1, men, shop) | hip-length, close fitted, a padded pigeon breast; buttons throat to hem (pitch 2.6 cm) and wrist to elbow on each sleeve | 5708 | the hose top shows 1-2 mm at the hip line in places, as the existing layer-1 `cote` does (cut.relayer ignores the hose's rim, RIM_CLEAR); a button can sit a few mm off the cloth after the later fit steps (cinch_in, sleeve_lie) |
| `buttoned_gown` (body, 1, women and well-born girls) | fitted, floor length, buttoned throat to hem; `sleeve` tight / tippet (elbow tippets), `neckline` high / round / low | 6260-7056 | buttons as above; checked on the woman, the heaviest body and a 130 cm child |
| `trained_gown` (over, 2, women, shop) | worn over the kirtle; floor-sweeping skirt running out behind into a train on the floor (`TRAIN_LEN` 0.22: its end ~39 cm behind the heels on the woman, ~42 on the heaviest body); elbow sleeves ending in long hanging tippets; `neckline` high / round / low | 7072-7372 | (lane TRAIN, 2026-12-10) the train is skinned as the skirt's back hem is (`gown.weights` carried on past the hem, onto the lower-skirt helpers), never the `root`: the game moves the root (person.ts: before the seat, on the mattress, at the saddle), and a root-skinned train sank under the floor when seated and jutted flat from a bed or a horse. Now it goes where the hem goes and swings with it in a walk. Limits: in the prayer kneel the helper lays the lower skirt over the shins, so the train stands as a short pressed lip over the heels and the shoe toes show behind it (as under any floor-length skirt, on the woman and the heaviest body alike); ahorse it hangs at stirrup height behind each foot as a flat lip of the hem; seated it lies under the seat. Checked in the mannequin view's clips (the skirt rule is cloth.ts itself; a skirt-weighted train does not depend on where the root is put) |
| `dagged_houppelande` (outer, 2, any, shop) | houppelande.py's gown (organ-pipe folds, high standing collar) built through its `dag` hooks, with huge hanging sleeves (a 30 cm bag falling beside the leg) and the hem and both sleeve mouths cut into leaf-shaped dags; the leaves' inner faces show the lining; `len` knee / floor | 8864 (knee), 9032 (floor) | the sleeve bags ride the forearm and hand rigidly (Z_CUFF binds to the arms), so in a deep arm swing they do not hang plumb |

`houppelande.author` gained an optional `dag` argument (default None: its own output unchanged, checked by
`compare_dressed.py`).
## The 2026-12-10 lane P3 pieces (torso: jack, short cloak, long gown, robe of estate)

Registered in `garments/wardrobe_registry.py` (built by `wkit.wbuild`); mapped in `gamemap/garment_map.py`
(lane P3 block); tried on a man, a woman, a child and the heaviest body by `gamemap/new_pieces_check.py`
(outfits 12-16; sheets `sheet_P3`, `sheet_P3b`).

| id | what | slot / layer | triangles | known limits |
|---|---|---|---|---|
| `jack` | quilted padded jacket, sleeved, closed down the front; `fitting` close (to the hip) / loose (upper thigh, fuller) | `over`, 2 | 9380 close, 9670 loose (polish 2026-12-10; was 4302 / 4382) | quilting = 10 carved channels, the mesh CUT along each groove (cut.split: the centre line and 7.5 mm either side) and only the centre band painted (trim = the cloth 38% darker, adapter), so each line is straight and ~8 mm wide neck to hem; `fit_over` restitches the cut vertices after the layering smooth (as buttoned_gown's buttons); sleeve rings carved only |
| `short_cloak` | round cloak to the hip, ring brooch on the RIGHT shoulder, open down the right side, the left arm under it | `outer`, 3 (cloak helper) | 2204 | the covered left arm lifts the cloth by arm weights; a raised left arm still shows the cloth stretching |
| `long_gown` | man's sober ankle gown: low standing collar, carved front placket, banded hem; `sleeve` wide / tight; `fitting` close (belted, gathered) / loose (falls from the chest) | `body`, 1 | 5294 wide, 4994 tight | -- |
| `robe_of_estate` | peer's floor-length mantle of state (the mantle's cut, to the floor), open front, tied at the breast by two gold cords to a knot with two long tasselled cords | `outer`, 3 (cloak helper) | 3456 | band, cords and tassels forced gold (`PIECE_TRIM_FORCE`); lining = the trim's fur (ermine / miniver) |
| `ermine_cape` | the robe's deep shoulder cape of white ermine to the elbows, black tails in staggered rows (the robe's `extra`; never worn alone) | `outer`, 3.3 | 2184 | white fur fixed (`PIECE_FIXED`), tails = trim forced black; `LIFT_OVER` (a veil goes over it), `HAIR_ON` |

* **Adapter**: under the jack a layer-1 garment's WIDE sleeve is worn tight (a bell sleeve ballooned the
  jack's padded one). The robe of estate takes a worn-down hood off (`HOOD_OFF_WITH`), as the fur mantle does.
* **Cloaks over clothes** (`short_cloak.clear_under`, used by all three cloaks): after `fit.cloak_rest` the upper
  part is pushed back outside the clothes under it (`fit.resolve_layers` against them without their rolled edges,
  then `fit.reverse_push` over their samples above the hip): on the heaviest the kirtle's rolled neckline came out
  through the short cloak in a row of holes. `motion.apply` measures a cloak's hem from the vertices the cloak
  helper carries at all when none is mostly on it (a hip-length cloak).
* **Known limits**: on the woman's body the kirtle has a point standing ~8 cm proud at the centre front of the waist
  (an existing kirtle fault, normally under her belt); a beltless jack over it shows a small chip of the kirtle.
## Wardrobe variety, lane H1: four women's hair styles and one for all (2026-12-10)

Five hair modules, registered in `garments/head_registry.py`, live the moment they exist (the adapter's
`HAIR_LEN_STYLES` names them; `_hair_who` reads WHO / FAITHS from the modules). Each is reached CHOSEN
(`physique.hair_style`) or as a hair-way pick; `head_plan.carve_style` gives it the sheet's length (and texture,
and a noblewoman's ribbon) on lane H1's own lines (`H1_LEN_STYLES`, `H1_TEX_STYLES`). Triangles: authored on the
neutral at the default length / after the carver (`garments/carve.py`, on the dressed sheet souls).

| id | what it is | triangles | known limits |
|---|---|---|---|
| `hair:chignon` (women) | the braided cap (`plaitkit.cap`, parted) drawn back to a round knot at the NAPE: two turns of plait lobes round a domed centre (`plaitkit.knot`); the knot grows with the length | 2128 / 7585 (long); under a straw hat 1227 / 4106 | the knot is a carved coil, not a smooth bun |
| `hair:face_plaits` (women) | the c. 1350-90 English fashion: the cap, and each side a plait hanging plumb in front of the ear from the temple to the jaw and looped back up to tuck in at the temple (`hairmass.plait` along a U path); `ribbon` for a noblewoman | 2666 / 10358 (long, ribbon); under the barbette 1584 / 4950 | the loop's back column lies over the ear; under a hat the loops' tops are cut `CUT_BELOW` (3.5 cm) under its band, the cap at the hat's own cut |
| `hair:half_up` (women) | the maiden's way: `longkit.long_grid` with no front hanks (`front=(100, 100), back0=100`, the new params) and the face line at the hairline -- the brow left open, the hair drawn back thin over the top into a small knot at the back of the crown, the rest falling loose down the back from behind the ears; `tex` wavy = gentle S-grooves (`carve_long`), `on` | 2300 (shoulder, wavy: grooved, not cut); under a straw hat 904 / 3410 | curly hair is carved as wavy |
| `hair:norse_knot` (women, `FAITHS = ("rel_norse",)`) | the cap drawn back to a knot standing out on the back of the head (`plaitkit.knot`, h 0.45), the tail falling from under it down the back as one broad carved lock (`lockkit.lock` on `plaitkit.back_path`), to the shoulders / shoulder blades / waist; `tex` and `on` the tail's | 3031 / 10488 (waist) | -- |
| `hair:collar_loose` (all) | the rolled bob's mass (`hairmass.fall_mass`) parted in the middle with no fringe, the brow open, falling to the collar (or the shoulders) in straight planes, ends not rolled; wavy / curly (curlkit's bob cloud); `under: coif` as the bob (`fall_under_coif`); `on` | 1960 / 6703 (collar); 2408 (shoulder, wavy); under a bycocket 1035 / 3539 | its silhouette is the rolled bob's |

* **Kits (new parameters, old output by default)**: `plaitkit.knot` (new: the coil of `hair_braids_coiled` at any
  place and size, with an optional second ring); `plaitkit.obstacles` / `back_path` `on=`; `longkit.long_grid`
  `front=`, `back0=`; `hairmass.fall_mass` / `fall_grid` `on=` (the worn pieces' points joined to the default
  `extra`).
* **Carving** (`carve.py`): chignon, face_plaits and norse_knot are BRAIDED (a gathered cap); chignon and face_plaits
  PARTED (lines to each side's knot half / loop); norse_knot KNOTTED (lines to the top of its knot, as a single plait's
  root). half_up and collar_loose are loose hair (or wavy / curly).
* **What shows** (`head_plan.py`, lane H1 lines): all five are cut at a banded hat's band (`HAIR_UNDER_BAND_STYLES`:
  straw hat, bycocket, feather hat, kam hat, barbette and fillet); the collar hair takes the coif's cut under a coif,
  the kettle hat, the priest's cap and the mitre (`HAIR_UNDER_COIF_H1`, `HAIR_UNDER_EDGE`) and lifts a kippah 9 mm; the
  four women's styles are hidden under a coif / kettle hat / priest's cap / mitre (they cannot be cut to a coif's
  edge, as braids). Veils, wimples, a hood worn up and the shells hide every style. half_up, norse_knot and
  collar_loose lie ON a fur collar, a fur mantle or plate (`HAIR_ON_STYLES`).
* **Measured** (`gamemap/new_pieces_check.py table`, lane H1 cases: every offered length, straight / wavy /
  curling, the woman and a girl of 13 on the child's body, the man for the collar hair): chignon, face_plaits and
  norse_knot have 0 hair vertices outside every covering (veil, veil and wimple, coif, kettle hat, straw hat,
  bycocket, barbette and fillet, a hood thrown back). half_up and collar_loose are 0 under the veils, the hidden
  coverings and the hats' crowns, but the table's ray from the head's centre still counts the HANGING hair under a
  hood thrown back (half_up 1-11), a coif's edge (collar 165 / 243), the barbette's strap (collar 52-178) and a
  bycocket's back brim (collar 4-15): the same counts as the styles they share a mass with, measured on the same
  bodies (rolled_bob: coif 170 / 256, fillet 47-161, bycocket 3-12, hood 4-30; long_loose: hood 156-194, fillet
  182-288). The renders (out/variety_stills/H1 in the epic worktree) show no hair through any covering.
* **Carving budgets hold**: every carved part under its budget on the sheet souls (largest: face_plaits 10358 of
  10531, norse_knot 10662 of 11808).
* **Known limits**: curly half_up is carved as wavy; the collar hair's silhouette is the rolled bob's tent; chignon
  is not in `HAIR_ON_STYLES` (its knot sits above a fur collar).
## Wardrobe variety lane H2: men's hair, and one style for all (2026-12-10)

Five carved hair modules (`garments/hair_<style>.py`, registered in `head_registry.py`), each a few
chunky masses and tapered locks from the existing kits; carve.py gouges and washes them like the rest.
Triangles are as authored on the neutral (the carver then refines within its budget).

| id | what it is | triangles | known limits |
|---|---|---|---|
| `hair:fringe_crop` (all; cropped / collar) | a hug-mass crop, fullest at the front, its fringe carried low on the brow in a few heavy lobes; to the collar the back runs to the nape's foot. Carved as `cropped` (carve.CROPPED_TOO) | 1848 (curly 2856) | under a coif it is hidden (the coif rule's tuple is not this lane's to edit); under the kettle hat, priest's cap and mitre it takes cropped's coif-cut fringe |
| `hair:queue` (men; shoulder / long / waist) | an unparted cap drawn back to a tie at the nape (a wrapped band), the tail three tapered locks side by side down the back, the middle longest; `on` lays it over a fur collar / mantle / plate (HAIR_ON). BRAIDED, its cap gathered to the tie (carve.NAPE_TIED) | 2374 (waist curly 4042) | hidden under the kettle hat, priest's cap, mitre and coif (as plaits are) |
| `hair:kegul` (men, `rel_tengri`; shoulder / long / waist) | the shaven crown, a short forelock lock down the brow, the side and back hair a ring parted down the back into two plaits, each looped up and tied behind its ear. BRAIDED + PARTED | 3440 - 4322 | the loops are tied up: longer hair hangs them only a little lower (never onto the shoulders); hidden under the kettle hat, priest's cap and coif |
| `hair:forelock` (men, `rel_slavic`; collar / shoulder / long / waist) | the oseledets: a bare head, a small tuft on the crown and one tapered lock over the left temple, behind the ear and down the nape beside the spine to its length; HAIR_ON | 744 (curly long 1236) | under a hood thrown back (chaperon / cowl down) it is built to the collar: the rest lies under the hood's bag (longer, it lay over the cape) |
| `hair:sidelocks` (men, `rel_jewish`; cropped / collar / shoulder) | cropped's mass (to the collar a crop grown over the ears to the nape; to the shoulder the rolled bob) and two tapered locks (ringlets when curly) from the corners before the ears, laid over the beard he wears (`beard` param from head_plan.BEARD_AWARE_STYLES) | 2444 - 3156 | on dark curly hair over a full dark beard the locks read only as ringlet columns at the face's edge; under a hood thrown back the shoulder length is built to the collar (the bob's ends lay over the cape: 15 vertices outside it in the table) |

* **Head plan**: every H2 style is in `HAIR_UNDER_BAND_STYLES` (cut at a brimmed hat's band,
  `hairmass.cut_under_hat`, now with `press=0.004`: the corners kept inside the crown are drawn in to
  4 mm off the skin -- a long face of a thick mass reaching up from below the band stood 3-7 mm
  through a bycocket at the temples; the default `press=None` is the old cut). `KIPPAH_LIFT_MM`:
  fringe_crop 12, queue 11, sidelocks 10 (kegul and forelock: a shaven crown). `carve_style` gives
  them `tex` and `len` from the sheet (`H2_TEX_STYLES`, `H2_LEN_STYLES`), chosen or hair-way pick.
  Shells (turban, bascinet, great helm, soroka, veils) hide them as every style.
* **Kits**: `plaitkit.obstacles` / `back_path` take `on` (default None: as before).
* **Checks** (`new_pieces_check.py table`, the `h2_*` cases: every length offered, the three textures,
  a youth of 13, the four beards, each faith): 0 hair vertices outside the bycocket, straw hat, kam hat,
  kippah, turban, kettle hat, bascinet, coif and a hood thrown back in all 17 cases.
* `HOOD_TUCK_STYLES` (forelock, sidelocks): under a chaperon / cowl worn down their `len` drops to collar.
  Sheet `sheet_h2` (seven figures; `SHEET_SOUL` gives each its style, length and faith).
## Wardrobe variety lane P5 (2026-12-10): legs and hanging things

Wardrobe pieces (`garments/wardrobe_registry.py`, built by `wkit.wbuild`); triangles on the neutral.

| id | what it is | triangles | known limits |
|---|---|---|---|
| `loose_trousers` `gather=ankle` | sirwal: full legs, carved folds falling onto a band gathered at the ankle | 3,590 | the bag over the band is carved, not a real overhang |
| `loose_trousers` `gather=wrapped` | porty: loose to the knee, the shin wound in onuchi, two dark criss-cross cords (TRIM) each way | 4,972 | the cords are separate square tubes on the cloth (drawn flat inside a boot); they wander a little where the shin is not round |
| `loose_trousers` `gather=knee` | Norse trousers: pleated thigh, dark band (TRIM) below the knee, calf close | 4,378 | |
| `leg_wraps` | winingas: a two-start spiral of carved bands ankle to under the knee, dark garter (TRIM), plain cloth leg above | 4,480 | the band edges are a 5 mm carved step: they read up close, faintly at room distance |
| `penner` | leather pen-case with cap and ring + horn inkhorn (TRIM) and stopper, on a cord from the belt, left hip-front (the hang row) | 504 | |
| `hunting_horn` | pale ox horn, brass lip / bands / mouthpiece and two chains (TRIM) from a belt hook, right hip toward the back | 820 | behind the hip: a seated figure's horn rides on the skirt weights like every hanging thing |

* **Legs at LAYER 0.5** (hose 0, footwear 0): above the boots and shoes so `fit_over` sees them and TUCKS the
  leg in (below a boot top, inside a shoe: 4.5 mm off the skin, the carving faded out there); a loose leg blouses
  down into the boot. Refit from the binding without the framework's layer push (it pushed the leg out over the
  boot).
* **`COVERED_AS = "hose"`** (new, `garments/cover.py`): a piece is covered wherever the hose would be, so every
  `COVERS_UNDER` tuple naming "hose" (boots, shoes, shirt, placket tunic, gown) drops its covered faces. No
  existing module sets it: existing figures are unchanged.
* **Carved lines are cut clean**: the leg mesh is split along every band, pleat groove and helix
  (`loose_trousers.periodic`: sin(2 pi psi) is continuous across the azimuth seam) before the shell is lifted.
* **Hanging row**: `penner` and `hunting_horn` are `kind="jewel", row="hang"` (one hanging thing per soul, beside
  any pouch, blade and belt). Colours: adapter `PIECE_FIXED` (case leather, pale horn), `PIECE_TRIM` (inkhorn horn,
  brass, the dark cords).
* **Seated**: the trousers take the skin weights of the very skin point each vertex was cut from. Seated, the
  body still comes 0.5-2 cm through the loose cloth in its folds (front of the groin, back of the knee; 2-5 %
  of the vertices, against ~0.5 % for the close hose; leg_wraps 1.3 %, 6 mm at most) -- under the tunic, or between thigh and calf. Smoothing the
  weights over the cloth made it worse (tried, 2026-12-10).
