import '@babylonjs/loaders/glTF';
import type { AssetContainer } from '@babylonjs/core';
import {
  ArcRotateCamera,
  Color3,
  Color4,
  DirectionalLight,
  Engine,
  HemisphericLight,
  LoadAssetContainerAsync,
  MeshBuilder,
  Scene,
  StandardMaterial,
  Vector3,
} from '@babylonjs/core';
import { Figure, uniformBones, type Soul } from '../mannequinview/mqFigure';
import type { PoseName, Table } from '../mannequinview/mqPose';
import type { StyleKey } from '../mannequinview/mqStyle';

/**
 * FIT STUDIO — tune how clothes sit on the mannequin people.
 *
 * A dev page (nothing here ships). spikes/mannequin/fitstudio/serve.mjs
 * serves it beside the DRESSER (fitstudio/server.py), which runs the real
 * fit pipeline: every change made here is sent as a set of tweaks
 * (garments/tune.py), one figure is dressed again by the same code the bake
 * uses, and the GLB comes back in a few seconds. Save writes
 * spikes/mannequin/fit_tweaks.json, which the bake reads.
 *
 * A tweak has a scope: one garment or every garment, and one build of body
 * (slim / average / heavy) or every build. The page mirrors tune.py's rule
 * for which scope wins, only to label where a value comes from; the dresser
 * is the one that applies it.
 */

// ---------------------------------------------------------------------------
// what the dresser tells us
// ---------------------------------------------------------------------------
interface Person {
  cid: string; name: string; category: string; sex: 'f' | 'm'; age: number | null;
  height_cm: number | null; weight_kg: number | null; bmi: number; build: string;
  traits: string[]; pregnant: boolean; words: Record<string, string | null>;
  describe: string; complexion: string | null; own_outfit: boolean;
}
interface Outfit { id: string; label: string; garments: string[] }
interface Knob {
  key: string; group: string; label: string; default: number; min: number; max: number; step: number;
  show: 'mm' | 'x' | 'n'; help: string; figure?: boolean;
}
type Vals = Record<string, number>;
type Tweaks = Record<string, Record<string, Vals>>;
interface State {
  people: Person[]; outfits: Outfit[]; knobs: Knob[]; builds: Array<{ name: string; bmi: number }>;
  neutral_bmi: number; ease_slots: string[]; poses: Record<string, Table>; saved: Tweaks; file: string;
  extra_bodies: boolean; suggested: Tweaks;
}
interface Garment { id: string; slot: string; layer: number; cut: boolean; space_mm?: Record<string, number> }
interface Dressed {
  id: string; ms: number; garments: Garment[];
  tape: Record<string, { bare_cm: number; dressed_cm: number }>; triangles: number; primitives: number;
}

const $ = <T extends HTMLElement>(id: string): T => document.getElementById(id) as T;
const el = <K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
};
const clone = <T>(x: T): T => JSON.parse(JSON.stringify(x)) as T;
/** JSON with every object's keys in order: two tweak sets holding the same
 *  values compare equal however they were built up. */
const canon = (x: unknown): string => JSON.stringify(x, (_k, v: unknown) => (v && typeof v === 'object' && !Array.isArray(v)
  ? Object.fromEntries(Object.entries(v as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) : v));

function fatal(msg: string): void {
  const f = $('fatal');
  f.style.display = 'flex';
  (f.firstElementChild as HTMLElement).textContent = msg;
}

async function api<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, body === undefined ? { cache: 'no-store' } : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const text = await r.text();
  let js: unknown;
  try {
    js = JSON.parse(text);
  } catch {
    throw new Error(`the dresser answered ${r.status} with something that is not JSON (is it still running?)`);
  }
  if (!r.ok) throw new Error((js as { error?: string }).error ?? `the dresser answered ${r.status}`);
  return js as T;
}

// ---------------------------------------------------------------------------
// the studio's own state
// ---------------------------------------------------------------------------
const LS = 'fitstudio.v1';
interface Prefs { cid?: string; outfit?: string; pose?: string; frame?: string; hair?: boolean; cat?: string; tweaks?: Tweaks }
const prefs: Prefs = (() => {
  try {
    return JSON.parse(localStorage.getItem(LS) ?? '{}') as Prefs;
  } catch {
    return {};
  }
})();
const remember = (): void => {
  try {
    localStorage.setItem(LS, JSON.stringify({ cid: person?.cid, outfit, pose, frame, hair, cat: catFilter, tweaks }));
  } catch {
    /* a private window: nothing is remembered */
  }
  // ... and tell the dresser what is on screen (unsaved), so a fault seen
  // here can be reproduced exactly; it never reaches the bake
  clearTimeout(workingTimer);
  workingTimer = window.setTimeout(() => {
    void fetch('/fit/working', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cid: person?.cid, name: person?.name, outfit, pose, hair, tweaks }),
    }).catch(() => undefined);
  }, 400);
};
let workingTimer = 0;

let S: State;
let tweaks: Tweaks = {};
let saved: Tweaks = {};
let person: Person | null = null;
let outfit = 'own';
let hair = true;
let pose: PoseName = 'stand';
let frame = 'whole';
let show: 'dressed' | 'xray' | 'body' = 'dressed';
let scopeG = '*';
let scopeB = '*';
let catFilter = 'all';
let buildFilter = 'all';
let search = '';
const undo: string[] = [];
let restored = false;

// the figure on screen and the one it is compared with
interface Shown { sig: string; res: Dressed; fig: Figure; box: AssetContainer }
let yours: Shown | null = null;
let before: Shown | null = null;
let bare: { cid: string; fig: Figure; box: AssetContainer } | null = null;
let holdBefore = false;

// ---------------------------------------------------------------------------
// which scope a knob's value comes from (tune.py's rule, mirrored for labels)
// ---------------------------------------------------------------------------
const knobOf = (key: string): Knob => S.knobs.find((k) => k.key === key)!;

function atBuild(key: string, gid: string | null, build: string): { value: number; from: [string, string] | null } {
  const chain: Array<[string | null, string]> = [[gid, build], [gid, '*'], ['*', build], ['*', '*']];
  for (const [g, b] of chain) {
    if (g === null) continue;
    const v = tweaks[g]?.[b]?.[key];
    if (v !== undefined) return { value: v, from: [g, b] };
  }
  return { value: knobOf(key).default, from: null };
}

/** What the slider shows at the chosen scope: the value a change here would replace. */
/** The garment scope a knob is edited at: the chosen one, or every garment for
 *  a knob that belongs to the whole figure (the belt). */
const scopeOf = (key: string): string => (knobOf(key).figure ? '*' : scopeG);

function atScope(key: string): { value: number; from: [string, string] | null; here: boolean } {
  const sg = scopeOf(key);
  const gid = sg === '*' ? null : sg;
  let r: { value: number; from: [string, string] | null };
  if (scopeB === '*') {
    const chain: Array<[string | null, string]> = [[gid, '*'], ['*', '*']];
    r = { value: knobOf(key).default, from: null };
    for (const [g, b] of chain) {
      if (g === null) continue;
      const v = tweaks[g]?.[b]?.[key];
      if (v !== undefined) {
        r = { value: v, from: [g, b] };
        break;
      }
    }
  } else {
    r = atBuild(key, gid, scopeB);
  }
  return { ...r, here: !!r.from && r.from[0] === sg && r.from[1] === scopeB };
}

const gName = (g: string): string => (g === '*' ? 'every garment' : g.replace(/_/g, ' '));
const bName = (b: string): string => (b === '*' ? 'every build' : `${b} builds`);

function setTweak(key: string, value: number | null): void {
  undo.push(JSON.stringify(tweaks));
  if (undo.length > 200) undo.shift();
  const sg = scopeOf(key);
  const drop = (g: string, b: string): void => {
    const s = tweaks[g]?.[b];
    if (!s || !(key in s)) return;
    delete s[key];
    if (!Object.keys(s).length) delete tweaks[g][b];
    if (!Object.keys(tweaks[g]).length) delete tweaks[g];
  };
  if (value === null) {
    drop(sg, scopeB);
  } else {
    ((tweaks[sg] ??= {})[scopeB] ??= {})[key] = value;
    // THE LAST CHANGE WINS on the figure in front of you: a value set earlier
    // at a narrower scope (this garment only, this build only) would beat the
    // one just set and the slider would seem dead. Those go.
    if (sg === '*') {
      const gs = knobOf(key).figure ? Object.keys(tweaks).filter((g) => g !== '*') : wornCut();
      for (const g of gs) for (const b of Object.keys(tweaks[g] ?? {})) drop(g, b);
    }
    if (scopeB === '*') for (const b of S.builds.map((x) => x.name)) drop(sg, b);
  }
  changed();
}

function changed(): void {
  restored = false;
  remember();
  renderKnobs();
  renderSave();
  pump();
}

// ---------------------------------------------------------------------------
// the stage
// ---------------------------------------------------------------------------
const canvas = $<HTMLCanvasElement>('c');
const engine = new Engine(canvas, true, { preserveDrawingBuffer: true, stencil: true, antialias: true });
const scene = new Scene(engine);
scene.clearColor = Color4.FromHexString('#322E2AFF');
scene.ambientColor = new Color3(0.42, 0.4, 0.38);
const cam = new ArcRotateCamera('cam', -Math.PI / 2, 1.45, 4, new Vector3(0, 0.9, 0), scene);
cam.fov = 0.5;
cam.minZ = 0.05;
cam.maxZ = 60;
cam.lowerRadiusLimit = 0.25;
cam.upperRadiusLimit = 12;
cam.wheelDeltaPercentage = 0.02;
cam.panningSensibility = 900;
cam.angularSensibilityX = 500;
cam.angularSensibilityY = 500;
cam.attachControl(canvas, true);
{
  // an even studio light: a soft sky, a key from the front left above, a low
  // fill from the right, a rim from behind -- the carved form reads from
  // every side the figure is turned to
  const sky = new HemisphericLight('sky', new Vector3(0, 1, 0), scene);
  sky.intensity = 0.62;
  sky.diffuse = new Color3(1.0, 0.97, 0.93);
  sky.groundColor = new Color3(0.36, 0.32, 0.28);
  sky.specular = Color3.Black();
  const key = new DirectionalLight('key', new Vector3(0.55, -0.75, 0.6), scene);
  key.intensity = 0.72;
  key.diffuse = new Color3(1.0, 0.96, 0.9);
  const fill = new DirectionalLight('fill', new Vector3(-0.8, -0.25, 0.45), scene);
  fill.intensity = 0.26;
  fill.specular = Color3.Black();
  const rim = new DirectionalLight('rim', new Vector3(-0.2, -0.5, -0.85), scene);
  rim.intensity = 0.34;
  rim.specular = Color3.Black();
  const floor = MeshBuilder.CreateDisc('floor', { radius: 1.25, tessellation: 64 }, scene);
  floor.rotation.x = Math.PI / 2;
  const fm = new StandardMaterial('floor', scene);
  fm.diffuseColor = Color3.FromHexString('#4A443D');
  fm.specularColor = Color3.Black();
  floor.material = fm;
  floor.isPickable = false;
}
const stool = MeshBuilder.CreateCylinder('stool', { diameter: 0.4, height: 1, tessellation: 24 }, scene);
{
  const sm = new StandardMaterial('stool', scene);
  sm.diffuseColor = Color3.FromHexString('#5A4632');
  sm.specularColor = Color3.Black();
  stool.material = sm;
  stool.isPickable = false;
  stool.setEnabled(false);
}
const STYLE: StyleKey = 'D';
const T0 = 2.0;

const VIEWS: Record<string, number> = {
  Front: -Math.PI / 2, 'Three-quarter': -Math.PI / 2 + 0.7, Side: 0, Back: Math.PI / 2,
};
const FRAMES: Record<string, { y: number; r: number; label: string }> = {
  whole: { y: 0.5, r: 2.55, label: 'Whole' },
  top: { y: 0.76, r: 1.45, label: 'Top half' },
  head: { y: 0.9, r: 0.78, label: 'Head and shoulders' },
  arm: { y: 0.66, r: 1.05, label: 'Sleeve' },
};
function height(): number {
  return (person?.height_cm ?? 166) / 100;
}
function applyFrame(keepAngle = true): void {
  const f = FRAMES[frame] ?? FRAMES.whole;
  const h = pose === 'sit' ? height() * 0.82 : height();
  cam.target = new Vector3(0, h * f.y, 0);
  cam.radius = Math.max(0.5, h * f.r);
  if (!keepAngle) {
    cam.alpha = VIEWS.Front;
    cam.beta = 1.45;
  }
}

function soulOf(p: Person, glb: string): Soul {
  return {
    cid: p.cid, category: p.category, name: p.name, age: p.age ?? 30, gender: p.sex === 'f' ? 'Female' : 'Male',
    glb, dressed: true, station: 'commoner', figure: { complexion: p.complexion ?? undefined },
    outfit_sentence: null, built: [], not_built_yet: [],
  };
}

async function loadFigure(p: Person, url: string, tag: string): Promise<{ fig: Figure; box: AssetContainer }> {
  const box = await LoadAssetContainerAsync(url, scene, { pluginExtension: '.glb' });
  for (const sk of box.skeletons) uniformBones(sk);
  const fig = new Figure(scene, soulOf(p, url), box, STYLE, S.poses, tag);
  fig.place(0, 0, 0, -1);
  return { fig, box };
}

function kneeY(fig: Figure): number {
  return fig.joints.get('shin.L')?.getAbsolutePosition().y ?? fig.hipY * 0.55;
}

/** Pose every figure alike and decide which of them is drawn. */
function stage(): void {
  const figs = [yours?.fig, before?.fig, bare?.fig].filter((f): f is Figure => !!f);
  let seat: number | null = null;
  for (const f of figs) {
    f.pose = 'rest';
    f.applyPose(T0, false);
    f.node.position.y = 0;
    f.node.computeWorldMatrix(true);
    for (const n of f.joints.values()) n.computeWorldMatrix(true);
    seat ??= kneeY(f) + 0.02;
    f.pose = pose;
    f.setFade(0);
    f.settle(T0, 0, seat);
    f.tick(T0);
  }
  stool.setEnabled(pose === 'sit' && seat !== null);
  if (seat !== null) {
    stool.scaling.y = seat - 0.03;
    stool.position.set(0, (seat - 0.03) / 2, 0.05);
  }
  const showBefore = holdBefore && !!beforeNow();
  const main = showBefore ? before : yours;
  for (const s of [yours, before]) {
    if (!s) continue;
    const on = s === main;
    for (const p of s.fig.parts) {
      const isBody = !p.garment;
      p.mesh.setEnabled(on && (show === 'dressed' || (show === 'xray' && !isBody)));
      p.mesh.visibility = show === 'xray' && !isBody ? 0.3 : 1;
    }
  }
  if (bare) for (const p of bare.fig.parts) p.mesh.setEnabled(show !== 'dressed');
  const v = $('viewing');
  v.textContent = showBefore ? 'As baked today' : 'Yours';
  v.classList.toggle('before', showBefore);
}

scene.onBeforeRenderObservable.add(() => {
  for (const f of [yours?.fig, before?.fig, bare?.fig]) f?.tick(T0);
});
engine.runRenderLoop(() => scene.render());
addEventListener('resize', () => engine.resize());

// ---------------------------------------------------------------------------
// dressing: one job at a time, always toward the latest wish
// ---------------------------------------------------------------------------
const sigOf = (tw: Tweaks): string => canon([person?.cid, outfit, hair, tw]);
/** The comparison figure, only while it is THIS person in THIS outfit as baked. */
const beforeNow = (): Shown | null => (before && before.sig === sigOf({}) ? before : null);
let running = false;
let lastError = '';

function busy(text: string | null, err = false): void {
  const b = $('busy');
  b.classList.toggle('on', text !== null);
  b.classList.toggle('err', err);
  b.textContent = text ?? '';
}

function drop(s: { fig: Figure; box: AssetContainer } | null): void {
  if (!s) return;
  s.fig.dispose();
  s.box.dispose();
}

async function dressOne(p: Person, tw: Tweaks, tag: string): Promise<{ res: Dressed; fig: Figure; box: AssetContainer }> {
  const res = await api<Dressed>('/fit/dress', { cid: p.cid, outfit, hair, tweaks: tw });
  const { fig, box } = await loadFigure(p, `/fit/glb/${res.id}.glb`, tag);
  return { res, fig, box };
}

async function pump(): Promise<void> {
  if (running || !person) return;
  running = true;
  try {
    for (;;) {
      const p: Person = person;
      const wantYours = sigOf(tweaks);
      const wantBefore = sigOf({});
      if (yours?.sig === wantYours && before?.sig === wantBefore && bare?.cid === p.cid) break;
      const t0 = performance.now();
      const tick = setInterval(() => busy(`Fitting ${p.name}... ${((performance.now() - t0) / 1000).toFixed(1)} s`), 100);
      try {
        if (bare?.cid !== p.cid) {
          const b = await loadFigure(p, `/fit/body/${encodeURIComponent(p.cid)}.glb`, 'bare');
          drop(bare);
          bare = { cid: p.cid, ...b };
          stage();
        }
        if (yours?.sig !== wantYours) {
          const d = await dressOne(p, JSON.parse(wantYours)[3] as Tweaks, 'yours');
          drop(yours);
          yours = { sig: wantYours, ...d };
          stage();
          renderMeasured();
          renderScope();
        } else if (before?.sig !== wantBefore) {
          // with no tweaks 'yours' IS the bake: the same file, not a second fit
          const d = wantYours === wantBefore
            ? { res: yours.res, ...(await loadFigure(p, `/fit/glb/${yours.res.id}.glb`, 'before')) }
            : await dressOne(p, {}, 'before');
          drop(before);
          before = { sig: wantBefore, ...d };
          stage();
          renderMeasured();
        }
        lastError = '';
      } catch (e) {
        lastError = String((e as Error).message ?? e);
        break;
      } finally {
        clearInterval(tick);
      }
    }
  } finally {
    running = false;
    if (lastError) busy(`Could not dress this: ${lastError}`, true);
    else busy(null);
    api_.ready = !lastError && !!yours && yours.sig === sigOf(tweaks);
  }
}

// ---------------------------------------------------------------------------
// the people
// ---------------------------------------------------------------------------
const CATS: Array<[string, string]> = [['all', 'Everyone'], ['soul', 'The eight'], ['person', 'Sample people'], ['types', 'Body types']];
function inCat(p: Person): boolean {
  if (catFilter === 'all') return true;
  if (catFilter === 'types') return p.category === 'grid' || p.category === 'tone' || p.category === 'neutral';
  return p.category === catFilter;
}
function describe(p: Person): string {
  const bits = [p.sex === 'f' ? 'woman' : 'man'];
  if (p.age !== null) bits.push(`${Math.round(p.age)}`);
  if (p.height_cm) bits.push(`${p.height_cm} cm`);
  if (p.weight_kg) bits.push(`${p.weight_kg} kg`);
  return bits.join(' · ');
}
function words(p: Person): string {
  const w = p.words ?? {};
  const out: string[] = [];
  if (w.body_fat) out.push(`${w.body_fat}`);
  if (w.body_shape) out.push(`${w.body_shape} build`);
  for (const k of ['shoulders', 'chest', 'arms', 'waist', 'hips', 'bust']) {
    if (w[k] && w[k] !== 'average' && w[k] !== 'proportionate') out.push(`${w[k]} ${k}`);
  }
  if (p.pregnant) out.push('pregnant');
  for (const t of p.traits) if (['Giant', 'Dwarf', 'Strong', 'Frail', 'Hunchbacked'].includes(t)) out.push(t.toLowerCase());
  return out.join(', ');
}

function renderPeople(): void {
  const cc = $('catChips');
  cc.replaceChildren(...CATS.map(([k, label]) => {
    const b = el('button', `chip${catFilter === k ? ' on' : ''}`, label);
    b.onclick = () => {
      catFilter = k;
      remember();
      renderPeople();
    };
    return b;
  }));
  const bc = $('buildChips');
  bc.replaceChildren(...['all', ...S.builds.map((b) => b.name)].map((k) => {
    const b = el('button', `chip${buildFilter === k ? ' on' : ''}`, k === 'all' ? 'Any build' : k[0].toUpperCase() + k.slice(1));
    b.onclick = () => {
      buildFilter = k;
      renderPeople();
    };
    return b;
  }));
  const q = search.trim().toLowerCase();
  const list = S.people.filter((p) => inCat(p) && (buildFilter === 'all' || p.build === buildFilter)
    && (!q || `${p.name} ${words(p)} ${p.describe}`.toLowerCase().includes(q)));
  const box = $('people');
  box.replaceChildren();
  const order: Array<[string, string, (p: Person) => boolean]> = [
    ['The eight sample souls', 'soul', (p) => p.category === 'soul'],
    ['Sample people', 'person', (p) => p.category === 'person'],
    ['Body types', 'types', (p) => p.category === 'grid' || p.category === 'tone' || p.category === 'neutral'],
  ];
  for (const [title, , test] of order) {
    const rows = list.filter(test);
    if (!rows.length) continue;
    box.append(el('div', 'grp', title));
    for (const p of rows) {
      const d = el('div', `person${person?.cid === p.cid ? ' on' : ''}`);
      d.append(el('div', 'nm', p.name), el('span', `tag ${p.build}`, `${p.build} · ${p.bmi.toFixed(0)}`));
      d.append(el('div', 'meta', [describe(p), words(p)].filter(Boolean).join(' — ')));
      d.onclick = () => pick(p);
      box.append(d);
    }
  }
  if (!list.length) box.append(el('div', 'grp', 'No one matches.'));
  if (!S.extra_bodies) {
    box.append(el('div', 'grp', 'Only the eight sample souls are baked. Run fitstudio/bake_people.py for the 30 sample people and the body types.'));
  }
}

function pick(p: Person): void {
  const first = person === null;
  person = p;
  if (outfit === 'own' && !p.own_outfit) outfit = 'shirt_overtunic';
  remember();
  renderPeople();
  renderOutfits();
  renderWho();
  renderScope();
  applyFrame(!first);
  pump();
}

function renderWho(): void {
  const w = $('who');
  (w.children[0] as HTMLElement).textContent = person?.name ?? '';
  (w.children[1] as HTMLElement).textContent = person
    ? `${describe(person)} · BMI ${person.bmi.toFixed(1)}${words(person) ? ` — ${words(person)}` : ''}` : '';
}

// ---------------------------------------------------------------------------
// the bar over the stage
// ---------------------------------------------------------------------------
function renderOutfits(): void {
  const sel = $<HTMLSelectElement>('outfit');
  sel.replaceChildren();
  if (person?.own_outfit) {
    const o = el('option', undefined, `${person.name.split(' ')[0]}'s own outfit`);
    o.value = 'own';
    sel.append(o);
  }
  for (const of of S.outfits) {
    const o = el('option', undefined, of.label);
    o.value = of.id;
    sel.append(o);
  }
  sel.value = outfit;
  if (sel.value !== outfit) {
    outfit = sel.value;
  }
  sel.onchange = () => {
    outfit = sel.value;
    remember();
    pump();
  };
}

function seg(id: string, items: Array<[string, string]>, current: () => string, set: (k: string) => void): () => void {
  const host = $(id);
  const lab = host.querySelector('label');
  const draw = (): void => {
    host.replaceChildren(...(lab ? [lab] : []), ...items.map(([k, label]) => {
      const b = el('button', current() === k ? 'on' : '', label);
      b.onclick = () => {
        set(k);
        draw();
      };
      return b;
    }));
  };
  draw();
  return draw;
}

// ---------------------------------------------------------------------------
// the scope, the knobs, the measurements
// ---------------------------------------------------------------------------
function wornCut(): string[] {
  const g = yours?.res.garments.filter((x) => x.cut).map((x) => x.id) ?? [];
  return [...new Set(g)];
}

function renderScope(): void {
  const sel = $<HTMLSelectElement>('scopeG');
  const worn = wornCut();
  const others = Object.keys(tweaks).filter((g) => g !== '*' && !worn.includes(g));
  const opts: Array<[string, string]> = [['*', 'Every garment'],
    ...worn.map((g): [string, string] => [g, `Only the ${gName(g)}`]),
    ...others.map((g): [string, string] => [g, `Only the ${gName(g)} (not worn now)`])];
  if (!opts.some(([k]) => k === scopeG)) opts.push([scopeG, `Only the ${gName(scopeG)} (not worn now)`]);
  sel.replaceChildren(...opts.map(([k, label]) => {
    const o = el('option', undefined, label);
    o.value = k;
    return o;
  }));
  sel.value = scopeG;
  sel.onchange = () => {
    scopeG = sel.value;
    renderScope();
    renderKnobs();
  };
  const chips = $('scopeB');
  chips.replaceChildren(...['*', ...S.builds.map((b) => b.name)].map((k) => {
    const b = el('button', `chip${scopeB === k ? ' on' : ''}`, k === '*' ? 'Every build' : k[0].toUpperCase() + k.slice(1));
    b.onclick = () => {
      scopeB = k;
      renderScope();
      renderKnobs();
    };
    return b;
  }));
  const note = $('scopeNote');
  if (!person) {
    note.textContent = '';
    return;
  }
  const A = S.builds;
  const x = Math.min(Math.max(person.bmi, A[0].bmi), A[A.length - 1].bmi);
  let mix = `all ${A[0].name}`;
  for (let i = 0; i + 1 < A.length; i++) {
    if (x >= A[i].bmi && x <= A[i + 1].bmi) {
      const t = (x - A[i].bmi) / (A[i + 1].bmi - A[i].bmi);
      mix = t < 0.03 ? `all ${A[i].name}` : t > 0.97 ? `all ${A[i + 1].name}`
        : `${Math.round((1 - t) * 100)}% ${A[i].name}, ${Math.round(t * 100)}% ${A[i + 1].name}`;
    }
  }
  note.textContent = `${person.name.split(' ')[0]} is BMI ${person.bmi.toFixed(1)}: fitted as ${mix}.`
    + (scopeB !== '*' && !mix.includes(scopeB) ? ` A change for ${bName(scopeB)} will not show on this body.` : '');
}

const shown = (k: Knob, v: number): number => (k.show === 'mm' ? v * 1000 : v);
const stored = (k: Knob, v: number): number => (k.show === 'mm' ? v / 1000 : v);
const places = (k: Knob): number => {
  const s = shown(k, k.step);
  return s >= 1 ? 0 : s >= 0.1 ? 1 : 2;
};
const UNIT: Record<string, string> = { mm: 'mm', x: '×', n: '' };
const openGroups = new Set<string>(['The big levers']);
const helpOpen = new Set<string>();

function renderKnobs(): void {
  const host = $('knobs');
  const groups: string[] = [];
  for (const k of S.knobs) if (!groups.includes(k.group)) groups.push(k.group);
  const worn = wornCut();
  host.replaceChildren(...groups.map((g) => {
    const d = el('details', 'group');
    d.open = openGroups.has(g);
    d.ontoggle = () => (d.open ? openGroups.add(g) : openGroups.delete(g));
    const sum = el('summary', undefined, g);
    const ks = S.knobs.filter((k) => k.group === g);
    const n = ks.filter((k) => Object.values(tweaks).some((bb) => Object.values(bb).some((vv) => k.key in vv))).length;
    if (n) sum.append(el('span', 'cnt', `${n} changed`));
    d.append(sum);
    for (const k of ks) d.append(knobRow(k, worn));
    return d;
  }));
}

function knobRow(k: Knob, worn: string[]): HTMLElement {
  const cur = atScope(k.key);
  const row = el('div', `knob${cur.here ? ' set' : ''}${helpOpen.has(k.key) ? ' showhelp' : ''}`);
  const r1 = el('div', 'row1');
  const lbl = el('span', 'lbl', k.label);
  const q = el('span', 'q', '?');
  q.title = k.help;
  q.onclick = () => {
    if (helpOpen.has(k.key)) helpOpen.delete(k.key);
    else helpOpen.add(k.key);
    row.classList.toggle('showhelp');
  };
  lbl.append(q);
  const num = el('input');
  num.type = 'number';
  num.min = String(shown(k, k.min));
  num.max = String(shown(k, k.max));
  num.step = String(shown(k, k.step));
  num.value = shown(k, cur.value).toFixed(places(k));
  const rst = el('button', 'rst', '↺');
  rst.title = `Remove this change (${gName(scopeG)}, ${bName(scopeB)})`;
  rst.onclick = () => setTweak(k.key, null);
  r1.append(lbl, num, el('span', 'unit', UNIT[k.show]), rst);
  const rng = el('input');
  rng.type = 'range';
  rng.min = String(k.min);
  rng.max = String(k.max);
  rng.step = String(k.step);
  rng.value = String(cur.value);
  rng.oninput = () => {
    num.value = shown(k, parseFloat(rng.value)).toFixed(places(k));
  };
  rng.onchange = () => setTweak(k.key, parseFloat(rng.value));
  rng.ondblclick = () => setTweak(k.key, null);
  num.onchange = () => {
    const v = stored(k, parseFloat(num.value));
    if (Number.isFinite(v)) setTweak(k.key, Math.min(k.max, Math.max(k.min, v)));
  };
  // where the value comes from, and who else has their own
  const notes: string[] = [];
  if (cur.here) notes.push('changed here');
  else if (cur.from) notes.push(`from ${gName(cur.from[0])}, ${bName(cur.from[1])}`);
  // A narrower scope beats this one: moving this slider then changes nothing
  // on the figure. Say so where it cannot be missed, with the way out.
  const overs: HTMLElement[] = [];
  if (scopeG === '*') {
    const own = worn.filter((g) => Object.values(tweaks[g] ?? {}).some((vv) => k.key in vv));
    if (own.length) {
      const o = el('div', 'over', `The ${own.map(gName).join(' and the ')} ${own.length > 1 ? 'have their' : 'has its'} own value for this, so this slider does not move ${own.length > 1 ? 'them' : 'it'}.`);
      const bt = el('button', undefined, 'Use this one');
      bt.title = `Remove the ${own.map(gName).join(', ')}'s own value`;
      bt.onclick = () => {
        undo.push(JSON.stringify(tweaks));
        for (const g of own) {
          for (const b of Object.keys(tweaks[g] ?? {})) {
            delete tweaks[g][b][k.key];
            if (!Object.keys(tweaks[g][b]).length) delete tweaks[g][b];
          }
          if (tweaks[g] && !Object.keys(tweaks[g]).length) delete tweaks[g];
        }
        changed();
        renderScope();
      };
      o.append(bt);
      overs.push(o);
    }
  }
  if (scopeB === '*') {
    const gid = scopeG === '*' ? null : scopeG;
    const diff = S.builds.map((b) => b.name).filter((b) => atBuild(k.key, gid, b).value !== cur.value);
    if (diff.length) {
      const mine = person ? diff.includes(person.build) : false;
      const o = el('div', mine ? 'over' : 'src', `${mine ? 'This person is fitted with' : 'There is'} a different value for ${diff.join(', ')} builds.`);
      overs.push(o);
    }
  }
  row.append(r1, rng, el('div', 'help', k.help), el('div', 'src', notes.join(' · ')), ...overs);
  return row;
}

const REGION_LABEL: Record<string, string> = {
  collar: 'Collar', shoulders: 'Shoulders', chest: 'Chest', waist: 'Waist', hips: 'Hips',
  upper_sleeve: 'Upper sleeve', forearm: 'Forearm', cuff: 'Cuff',
};

function renderMeasured(): void {
  // the tape under the figure: how much girth the clothes add
  const tape = $('tape');
  const now = yours?.res.tape ?? {};
  const was = beforeNow()?.res.tape ?? {};
  const t = el('table');
  const hr = el('tr');
  for (const h of ['Round the', 'bare', 'dressed', 'clothes add', 'as baked']) hr.append(el('th', undefined, h));
  t.append(hr);
  for (const line of ['chest', 'waist', 'hips']) {
    const a = now[line];
    if (!a) continue;
    const add = a.dressed_cm - a.bare_cm;
    const tr = el('tr');
    tr.append(el('td', undefined, line), el('td', undefined, `${a.bare_cm.toFixed(0)} cm`), el('td', undefined, `${a.dressed_cm.toFixed(0)} cm`));
    const b = was[line];
    const wasAdd = b ? b.dressed_cm - b.bare_cm : null;
    const cls = wasAdd === null || Math.abs(add - wasAdd) < 0.25 ? 'same' : add < wasAdd ? 'down' : 'up';
    tr.append(el('td', cls, `+${add.toFixed(1)} cm`), el('td', 'same', wasAdd === null ? '...' : `+${wasAdd.toFixed(1)} cm`));
    t.append(tr);
  }
  tape.replaceChildren(t);
  tape.style.display = Object.keys(now).length ? '' : 'none';

  // each garment's space off the skin, by region
  const host = $('measured');
  const gs = (yours?.res.garments ?? []).filter((g) => g.cut && g.space_mm);
  host.replaceChildren();
  if (!gs.length) {
    host.style.display = 'none';
    return;
  }
  host.style.display = '';
  host.append(el('h3', undefined, 'Space between cloth and skin (mm, typical) — now, and as baked'));
  const tb = el('table');
  const h = el('tr');
  h.append(el('th', undefined, ''));
  for (const g of gs) h.append(el('th', undefined, gName(g.id)));
  tb.append(h);
  for (const r of Object.keys(REGION_LABEL)) {
    if (!gs.some((g) => g.space_mm?.[r] !== undefined)) continue;
    const tr = el('tr');
    tr.append(el('td', undefined, REGION_LABEL[r]));
    for (const g of gs) {
      const v = g.space_mm?.[r];
      const w = beforeNow()?.res.garments.find((x) => x.id === g.id)?.space_mm?.[r];
      const td = el('td');
      if (v === undefined) td.textContent = '';
      else {
        const cls = w === undefined || Math.abs(v - w) < 0.6 ? '' : v < w ? 'down' : 'up';
        td.append(el('span', cls, v.toFixed(0)));
        if (w !== undefined) td.append(el('span', 'was', ` (${w.toFixed(0)})`));
      }
      tr.append(td);
    }
    tb.append(tr);
  }
  host.append(tb);
}

function renderSave(): void {
  const dirty = canon(tweaks) !== canon(saved);
  const n = Object.values(tweaks).reduce((a, bb) => a + Object.values(bb).reduce((c, vv) => c + Object.keys(vv).length, 0), 0);
  const note = $('saveNote');
  note.classList.toggle('dirty', dirty);
  note.textContent = dirty ? `${restored ? 'Unsaved changes from last time were brought back. ' : 'Not saved yet. '}${n} change${n === 1 ? '' : 's'} in all. The bake uses only what is saved.`
    : n ? `Saved: ${n} change${n === 1 ? '' : 's'} in fit_tweaks.json. The next bake uses them.` : 'No changes: the cut as baked today.';
  $<HTMLButtonElement>('save').disabled = !dirty;
  $<HTMLButtonElement>('revert').disabled = !dirty;
  $<HTMLButtonElement>('clearAll').disabled = n === 0;
  $<HTMLButtonElement>('clearScope').disabled = !tweaks[scopeG]?.[scopeB];
}

// ---------------------------------------------------------------------------
// testing handle (as the mannequin viewer's __mq)
// ---------------------------------------------------------------------------
interface FitApi {
  ready: boolean; error: () => string; state: () => unknown;
  set: (g: string, b: string, key: string, v: number | null) => void;
  pick: (cid: string, outfit?: string) => void; view: (v: string, f?: string, show?: string) => void;
  before: (on: boolean) => void;
  cam: (alpha: number, beta: number, radius: number, ty: number) => void;
}
const api_: FitApi = {
  ready: false,
  error: () => lastError,
  state: () => ({ person: person?.cid, outfit, tweaks, yours: yours?.res, before: before?.res, running }),
  set: (g, b, key, v) => {
    scopeG = g;
    scopeB = b;
    api_.ready = false;
    setTweak(key, v);
    renderScope();
  },
  pick: (cid, of) => {
    const p = S.people.find((x) => x.cid === cid || x.name === cid);
    if (!p) throw new Error(`no person ${cid}`);
    if (of) outfit = of;
    api_.ready = false;
    pick(p);
  },
  view: (v, f, sh) => {
    if (f) frame = f;
    applyFrame(true);
    cam.alpha = VIEWS[v] ?? VIEWS.Front;
    cam.beta = 1.45;
    if (sh) show = sh as typeof show;
    stage();
  },
  before: (on) => {
    holdBefore = on;
    stage();
  },
  cam: (alpha, beta, radius, ty) => {
    cam.target = new Vector3(0, ty, 0);
    cam.alpha = alpha;
    cam.beta = beta;
    cam.radius = radius;
  },
};
(window as unknown as { __fit: FitApi }).__fit = api_;

// ---------------------------------------------------------------------------
// start
// ---------------------------------------------------------------------------
async function main(): Promise<void> {
  S = await api<State>('/fit/state');
  saved = clone(S.saved);
  // the working set of last time, cleared or not, so a closed window loses nothing
  tweaks = prefs.tweaks !== undefined ? clone(prefs.tweaks) : clone(saved);
  restored = canon(tweaks) !== canon(saved);
  hair = prefs.hair ?? true;
  if (prefs.pose && ['stand', 'rest', 'gesture', 'bow', 'sit'].includes(prefs.pose)) pose = prefs.pose as PoseName;
  if (prefs.frame && FRAMES[prefs.frame]) frame = prefs.frame;
  if (prefs.cat) catFilter = prefs.cat;
  outfit = prefs.outfit ?? 'own';

  seg('poseSeg', [['stand', 'Standing'], ['rest', 'As bound'], ['gesture', 'Gesturing'], ['bow', 'Bowing'], ['sit', 'Sitting']],
    () => pose, (k) => {
      pose = k as PoseName;
      remember();
      stage();
      applyFrame(true);
    });
  seg('viewSeg', Object.keys(VIEWS).map((k): [string, string] => [k, k]), () => '', (k) => {
    cam.alpha = VIEWS[k];
    cam.beta = 1.45;
  });
  seg('frameSeg', Object.entries(FRAMES).map(([k, f]): [string, string] => [k, f.label]), () => frame, (k) => {
    frame = k;
    remember();
    applyFrame(true);
  });
  const drawShow = seg('showSeg', [['dressed', 'Dressed'], ['xray', 'See through'], ['body', 'Body only'], ['hair', 'Hair']],
    () => '', (k) => {
      if (k === 'hair') {
        hair = !hair;
        remember();
        pump();
      } else {
        show = k as typeof show;
        stage();
      }
      markShow();
    });
  const markShow = (): void => {
    drawShow();
    const bs = $('showSeg').querySelectorAll('button');
    bs.forEach((b) => b.classList.remove('on'));
    bs[['dressed', 'xray', 'body'].indexOf(show)]?.classList.add('on');
    if (hair) bs[3]?.classList.add('on');
  };
  markShow();

  $<HTMLInputElement>('search').oninput = (e) => {
    search = (e.target as HTMLInputElement).value;
    renderPeople();
  };
  $('save').onclick = async () => {
    try {
      const r = await api<{ saved: Tweaks; file: string }>('/fit/save', { tweaks });
      saved = clone(r.saved);
      tweaks = clone(r.saved);
      remember();
      renderKnobs();
      renderSave();
    } catch (e) {
      busy(`Could not save: ${(e as Error).message}`, true);
    }
  };
  $('revert').onclick = () => {
    undo.push(JSON.stringify(tweaks));
    tweaks = clone(saved);
    changed();
  };
  $('clearAll').onclick = () => {
    undo.push(JSON.stringify(tweaks));
    tweaks = {};
    changed();
  };
  $('suggest').onclick = () => {
    // laid OVER the working set, scope by scope: what the user has set that
    // the suggestion does not name is kept
    undo.push(JSON.stringify(tweaks));
    for (const [g, bb] of Object.entries(S.suggested ?? {})) {
      for (const [b, vv] of Object.entries(bb)) Object.assign(((tweaks[g] ??= {})[b] ??= {}), vv);
    }
    changed();
  };
  $('clearScope').onclick = () => {
    if (!tweaks[scopeG]?.[scopeB]) return;
    undo.push(JSON.stringify(tweaks));
    delete tweaks[scopeG][scopeB];
    if (!Object.keys(tweaks[scopeG]).length) delete tweaks[scopeG];
    changed();
  };

  const typing = (e: KeyboardEvent): boolean => {
    const t = e.target as HTMLElement | null;
    return !!t && (t.tagName === 'INPUT' && (t as HTMLInputElement).type !== 'range' || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA');
  };
  addEventListener('keydown', (e) => {
    if (e.code === 'Space' && !typing(e)) {
      e.preventDefault();
      if (!holdBefore) {
        holdBefore = true;
        stage();
      }
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !typing(e)) {
      const last = undo.pop();
      if (last !== undefined) {
        tweaks = JSON.parse(last) as Tweaks;
        changed();
      }
    }
  });
  addEventListener('keyup', (e) => {
    if (e.code === 'Space' && holdBefore) {
      holdBefore = false;
      stage();
    }
  });
  addEventListener('blur', () => {
    if (holdBefore) {
      holdBefore = false;
      stage();
    }
  });
  addEventListener('beforeunload', (e) => {
    if (canon(tweaks) !== canon(saved)) e.preventDefault();
  });

  renderPeople();
  renderKnobs();
  renderSave();
  renderMeasured();
  const start = S.people.find((p) => p.cid === prefs.cid) ?? S.people.find((p) => p.name.startsWith('Thorstein')) ?? S.people[0];
  pick(start);
}

main().catch((e) => fatal(`The Fit Studio could not start.\n\n${(e as Error).message ?? e}\n\nIs the dresser running? Start both with "Fit Studio.cmd".`));
