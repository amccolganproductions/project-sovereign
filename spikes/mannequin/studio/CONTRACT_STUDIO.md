# Body studio — the contract between the MODEL lane and the PAGE lane

Both lanes build against exactly this. If the MODEL lane must deviate, it writes the deviation into
`spikes/mannequin/studio/CONTRACT_STUDIO.md` in its worktree and says so in its report.

## Files the page loads (all published side by side with the page; fetched by RELATIVE url)
- `annyModel.js` — an ES module, no dependencies, no network except the two fetches below.
- `anny_studio.json` — model metadata (slider catalogue, groups, counts, offsets into the bin).
- `anny_studio.bin` — packed arrays (template, targets, faces, regressor, skin weights). Budget ≤ 8 MB.
- `people.json` — the 30 people (shape below).
- `portraits/<id>.jpg` — painted portraits for the people who have one (~640 px tall).

## The module API
```js
// annyModel.js
export async function loadModel(baseUrl = './') // fetches baseUrl+'anny_studio.json' and baseUrl+'anny_studio.bin'
  -> Promise<Model>

Model = {
  nVerts: number,
  faces: Uint32Array,              // triangle indices into the vertex arrays (3 per face)
  sliders: Array<{ id: string, label: string, group: string, min: number, max: number,
                   default: number, step: number, help?: string,
                   faceMode?: 'nose_mouth' }>,   // everything the user may move; a slider marked
                   // faceMode 'nose_mouth' (brow, nose and lip shape) only does anything in that face mode —
                   // the page shows it only then
  groups: Array<{ id: string, label: string, advanced: boolean }>,   // display order; advanced ones start collapsed
  faceModes: Array<{ id: 'blank' | 'nose_mouth', label: string }>,  // 'blank' first
  build(person, values, face = 'blank') -> Float32Array,
      // person = { gender: number, age: number }  (Anny's own parameters, taken from people.json;
      //          the user never moves these)
      // values = { [sliderId]: number } — a missing id means that slider's default
      // face = 'blank': eyes, brows, nose, lips and mouth all smoothed away (skull, jaw, chin, cheeks,
      //                 ears kept);
      //        'nose_mouth': ONLY the eyes smoothed away; the brows (brow ridge), the nose and the mouth
      //                 KEPT, lips sealed (no mouth opening, no holes). Label: 'Nose, mouth and brows'.
      // returns xyz per vertex: REST pose, Y-up, metres, feet on y = 0, facing +Z
      // (both face modes share one topology, so the page can switch without rebuilding the mesh)
  pose(positions, name) -> Float32Array,   // name: 'rest' (identity copy) | 'arms_down'
  normals(positions) -> Float32Array,       // smooth vertex normals for `faces`
  measure(restPositions) -> { height_cm: number, mass_kg: number },
  solveHeightWeight(person, values, target) -> values
      // target = { height_cm, weight_kg }; returns a NEW values object in which ONLY the
      // sliders with id 'height' and 'weight' changed, so the body hits the targets
      // (within 0.5 cm and 0.5 kg where reachable; best effort and clamped to range otherwise)
}
```
Performance: `build` + `normals` for one person under 8 ms on a desktop browser, so the page can
rebuild on every slider input frame.

## people.json
```js
[{
  id: "<world>__<cid>",            // safe for a db path segment: letters, digits, _ - . ~ : @ +
  world, cid, name, age_years, sex: "Male"|"Female", is_noble, roles: [], titles: [],
  religion_id, physical_traits: [], visible_traits: [], pregnant: false,
  physique: { ...the full rolled sheet: height_cm, weight_kg, body_fat, body_shape, shoulders,
              chest, arms, waist, hips, legs, feet, bust, hair_length, hair_colour, face_shape,
              complexion, eye_shape, eye_colour, nose, mouth, jaw, facial_hair?, ... },
  describe: "the sheet as the game's one-sentence description",
  prose: "the enrichment LLM's physical description, or ''",
  portrait: "portraits/<id>.jpg" | null,
  why: "why this person is in the sample",
  person: { gender, age },          // Anny parameters, fixed per person
  start: { [sliderId]: number },    // what the CURRENT algorithm makes of this sheet, in slider space
  target: { height_cm, weight_kg }, // the sheet's rolled height and weight
  start_measure: { height_cm, mass_kg }   // measure(build(person, start)) — equals target within tolerance
}]
```

## What the page stores (db capability; the MODEL lane never writes these)
One document per person at `bodies/<id>`:
`{ values: {sliderId: number}, notes: string, done: boolean, pose: "rest"|"arms_down",
   face: "blank"|"nose_mouth", updatedAt: ISO string }`
(`face` is the head the user last looked at for that person; a page-wide Face toggle sets it.)
Only sliders the user has moved need to be stored, but storing the full `values` map is fine.
