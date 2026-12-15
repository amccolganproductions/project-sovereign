import type { FamilyTreePayload, TreeRel, TreeRoot, TreeUnion } from '../net/BackendAPI';
import { portraitEl } from './portrait';
import { zoomOf } from './uiZoom';

/**
 * The family tree — ONE renderer, rooted on ANY soul, drawn as a genealogical
 * CHART rather than a stack of labelled cards.
 *
 * The HUD's House panel and a dossier's Family view both draw this, from the
 * same `/api/character/{cid}/tree` payload. The server has already decided what
 * the player may see: a relative the player does not know OF is simply absent
 * from `nodes`, and a soul whose kin are closed to him arrives `veiled`. This
 * component renders what it is given and must never try to fill a gap in.
 *
 * The shape is the one every printed pedigree uses:
 *
 *   · spouses stand side by side, joined by a marriage line with a KNOT on it
 *   · the children hang from that knot: one drop, a sibling bar, a drop each
 *   · a face carries a NAME and its years, nothing else — the relation to the
 *     root is a hover tooltip, because a chart that captions every face
 *     "Sibling’s spouse" is a table pretending to be a chart. The one host
 *     that asks otherwise (`captions`, for the intro chronicle) is a page
 *     that is read rather than explored, where no one will hover anything
 *
 * Positions are computed first (a small Reingold–Tilford: a unit is centred
 * over the block of its children, sibling blocks are packed side by side), and
 * ONLY THEN are the lines drawn, into one <svg> beneath the faces in the same
 * coordinate space. Drawing lines from measured DOM would tie the chart to
 * layout timing and to the scroll position; this way a scroll moves the whole
 * picture, lines and faces together, because they share one positioned box.
 */

const SVG_NS = 'http://www.w3.org/2000/svg';

/** Geometry. All of it is in the chart's own pixels, before any fit-scaling. */
const FACE_W = 96; // the width of one face node (portrait + caption)
const PORT_BAND = 64; // a FIXED portrait band, so the root's bigger face keeps the marriage line straight
const NODE_H = 110;
const IN_GAP = 30; // between two faces of one couple — the knot lives here
const UNIT_GAP = 30; // between two couple units in a row
const ROW_H = 178;
const PAD = 24;
const R_FACE = 23; // portrait radius, ordinary face (46px)
const R_ROOT = 31; // portrait radius, the root's face (62px)
const LINE_Y = PORT_BAND / 2; // the marriage line, measured from a node's top
const BAR_UP = 32; // the sibling bar sits this far above the children's row

export interface FamilyTreeOpts {
  /** Open that soul's dossier. Every face but the player's own is clickable. */
  onOpen: (id: string) => void;
  /** The player's cid, when he stands somewhere in this tree. */
  youId?: string;
  /**
   * Let the player's OWN face open too, through the same `onOpen`.
   *
   * Off by default: on the intro slides and anywhere else without a card of
   * your own to show, a self-click is a dead link. The HUD's House panel has
   * one (`HUDBar.openSelf` draws exactly this dossier), so it asks for it.
   */
  selfOpens?: boolean;
  /** The soul this chart is ABOUT — the slide's or dossier's subject, which is not always the player. */
  focusId?: string;
  /** Backend origin, so painted faces load rather than initials alone. */
  portraitBase?: string;
  /**
   * The class for the "no tree to draw" line. Defaults to the HUD panel's
   * `hud-empty` — which paints PARCHMENT text, right on the panel's dark field
   * and invisible on the dossier's parchment one. The dossier passes its own.
   */
  emptyClass?: string;
  /**
   * `inline` (the HUD panel) wraps the chart in its own scroller; `lightbox`
   * leaves scrolling to the panel that hosts it.
   */
  mode?: 'inline' | 'lightbox';
  /**
   * Write the relation UNDER each face as well as into its tooltip.
   *
   * Off everywhere by default, and deliberately: a chart that captions every
   * face "Sibling's spouse" is a table pretending to be a chart, and the HUD
   * and the dossier are both explored with a mouse, where hover answers.
   * The intro chronicle is the exception — it is READ, once, by someone
   * meeting this house for the first time and clicking nothing, so there the
   * caption is the only way the answer ever arrives. Same phrasing either
   * way: it is the tooltip's own sentence, not a second wording.
   */
  captions?: boolean;
}

/* ------------------------------------------------------------------ model */

/** One soul on the chart. The root carries the pseudo-relation `self`. */
interface Soul {
  id: string;
  name: string;
  named: boolean;
  gender: string;
  dob: string | null;
  died: string | null;
  deceased: boolean;
  is_noble: boolean;
  house: string | null;
  twin: boolean;
  litter: number;
  rel: TreeRel | 'self';
  via: string | null;
  /** Ids of this soul's parents that are themselves drawn on this chart. */
  parents: string[];
  gen: number;
  /** No sheet behind them yet — a name and a kin edge and nothing else. */
  placeholder: boolean;
  /** Years, when the server sends them (the minor fence's word below). */
  age: number | null;
}

/** MIRROR: backend/db/ages.py ROMANCE_MIN — a promise with a soul under it in
 *  it (or of unknown years) is "promised by the houses", never "betrothed"
 *  (Realm Statecraft 3.1, the minor fence). */
const ROMANCE_MIN = 18;

/** Which row a relation belongs on. A partner takes their partner's row. */
const GEN: Record<TreeRel, number> = {
  grandparent: -2,
  parent: -1,
  spouse: 0,
  widow: 0,
  concubine: 0,
  patron: 0,
  betrothed: 0,
  sibling: 0,
  sibling_spouse: 0,
  child: 1,
  child_spouse: 1,
  grandchild: 2,
};

/** A gap between two adjacent faces of one unit — where the knot is drawn. */
interface Gap {
  union: TreeUnion;
  /** The index of the face to the LEFT of the gap. */
  leftIdx: number;
}

/** A face somewhere in a unit — the thing a drop line actually lands on. */
interface KidRef {
  unit: Unit;
  memberIdx: number;
}

/** Everything hanging off one knot (or off one lone parent's face). */
interface Group {
  attach: { kind: 'knot'; gapIdx: number } | { kind: 'member'; idx: number };
  kids: KidRef[];
}

/** A chain of faces standing shoulder to shoulder: an anchor and their partners. */
interface Unit {
  members: Soul[];
  gaps: Gap[];
  groups: Group[];
  gen: number;
  width: number;
  x: number;
  y: number;
}

function unionKey(a: string, b: string): string {
  return a < b ? `${a}|${b}` : `${b}|${a}`;
}

function yearOf(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const m = /^(-?\d{1,4})/.exec(iso.trim());
  return m ? m[1] : null;
}

function isFemale(gender: string | null | undefined): boolean {
  return (gender ?? '').toLowerCase().startsWith('f');
}

function emptyEl(text: string, cls: string): HTMLElement {
  const el = document.createElement('div');
  el.className = cls;
  el.textContent = text;
  return el;
}

/** Oldest first; an unknown birthdate sinks to the end of the line. */
function byBirth(a: Soul, b: Soul): number {
  return (a.dob ?? '9999').localeCompare(b.dob ?? '9999');
}

/** Union order: wives before concubines (a concubine sat nearer the lord
 *  than his wives), then the earliest match first, and a tie broken
 *  deterministically. */
function byUnionDate(x: TreeUnion, y: TreeUnion): number {
  const kept = Number(x.status === 'concubine') - Number(y.status === 'concubine');
  if (kept !== 0) return kept;
  const d = (x.since ?? '9999').localeCompare(y.since ?? '9999');
  return d !== 0 ? d : unionKey(x.a, x.b).localeCompare(unionKey(y.a, y.b));
}

/**
 * The unions, as the server sends them — or as the relations imply them.
 *
 * The `unions` array is the truth when it is there. The fallback exists because
 * a marriage line with no union record would draw a couple as two strangers
 * standing next to each other: `rel` + `via` already say who married whom, so
 * a chart against an older server still reads as a chart.
 */
function unionsFrom(data: FamilyTreePayload, souls: Map<string, Soul>): TreeUnion[] {
  const given = data.unions ?? [];
  const out: TreeUnion[] = [];
  const seen = new Set<string>();
  for (const u of given) {
    if (!souls.has(u.a) || !souls.has(u.b)) continue;
    const k = unionKey(u.a, u.b);
    if (seen.has(k)) continue;
    seen.add(k);
    out.push(u);
  }
  const add = (a: string, b: string, status: TreeUnion['status']): void => {
    if (!souls.has(a) || !souls.has(b) || a === b) return;
    const k = unionKey(a, b);
    if (seen.has(k)) return;
    seen.add(k);
    out.push({ a, b, status, since: null });
  };
  const rootId = data.root.id;
  for (const s of souls.values()) {
    if (s.rel === 'spouse' || s.rel === 'betrothed') add(rootId, s.id, 'wed');
    else if (s.rel === 'widow') add(s.id, rootId, 'widowed');
    else if (s.rel === 'concubine') add(s.id, rootId, 'concubine');
    else if (s.rel === 'patron') add(rootId, s.id, 'concubine');
    else if ((s.rel === 'sibling_spouse' || s.rel === 'child_spouse') && s.via) add(s.via, s.id, 'wed');
  }
  // The parents, and each parent's own pair of parents: a couple by implication.
  const pairUp = (pool: Soul[]): void => {
    if (pool.length === 2) add(pool[0].id, pool[1].id, 'wed');
  };
  const parents = [...souls.values()].filter((s) => s.rel === 'parent');
  pairUp(parents);
  for (const p of parents) {
    pairUp([...souls.values()].filter((s) => s.rel === 'grandparent' && s.via === p.id));
  }
  return out;
}

/**
 * Which of the drawn souls are this one's parents.
 *
 * `parents` from the server is authoritative and already filtered to ids on the
 * chart. The `rel`/`via` fallback keeps an older payload drawing: a child hangs
 * off the root, a grandchild off the child named by `via`.
 */
function parentsOf(s: Soul, souls: Map<string, Soul>, rootId: string): string[] {
  const given = (s.parents ?? []).filter((id) => souls.has(id) && id !== s.id);
  if (given.length) return given;
  if (s.rel === 'child') return souls.has(rootId) ? [rootId] : [];
  if (s.rel === 'grandchild' && s.via && souls.has(s.via)) return [s.via];
  if (s.rel === 'sibling' || s.rel === 'self') {
    return [...souls.values()].filter((p) => p.rel === 'parent').map((p) => p.id);
  }
  if (s.rel === 'parent') {
    return [...souls.values()].filter((g) => g.rel === 'grandparent' && g.via === s.id).map((g) => g.id);
  }
  return [];
}

/* ----------------------------------------------------------------- layout */

function makeUnit(members: Soul[], gen: number): Unit {
  const n = members.length;
  return {
    members,
    gaps: [],
    groups: [],
    gen,
    width: n ? n * FACE_W + (n - 1) * IN_GAP : 0,
    x: 0,
    y: 0,
  };
}

/** Move a whole subtree sideways. Positions are relative until the last shift. */
function shiftUnit(u: Unit, dx: number, seen: Set<Unit>): void {
  if (seen.has(u)) return;
  seen.add(u);
  u.x += dx;
  for (const g of u.groups) for (const k of g.kids) shiftUnit(k.unit, dx, seen);
}

/** The kid units of one unit, each counted once, in group order. */
function kidUnits(u: Unit): Unit[] {
  const out: Unit[] = [];
  const seen = new Set<Unit>();
  for (const g of u.groups) {
    for (const k of g.kids) {
      if (seen.has(k.unit)) continue;
      seen.add(k.unit);
      out.push(k.unit);
    }
  }
  return out;
}

/**
 * Reingold–Tilford, the short version: lay every child subtree out side by
 * side, then centre this unit over the block they occupy. A subtree is as wide
 * as the wider of (its own faces) and (its children's blocks), so two subtrees
 * packed with a gap between them can never overlap.
 */
function layoutUnit(u: Unit, done: Set<Unit>): number {
  if (done.has(u)) return u.width;
  done.add(u);
  const kids = kidUnits(u);
  let cursor = 0;
  for (const c of kids) {
    const w = layoutUnit(c, done);
    shiftUnit(c, cursor, new Set());
    cursor += w + UNIT_GAP;
  }
  const kidsWidth = kids.length ? cursor - UNIT_GAP : 0;
  const width = Math.max(u.width, kidsWidth);
  if (kids.length && kidsWidth < width) {
    const dx = (width - kidsWidth) / 2;
    for (const c of kids) shiftUnit(c, dx, new Set());
  }
  u.x = (width - u.width) / 2;
  return width;
}

/* ------------------------------------------------------------------- draw */

interface Pt {
  x: number;
  y: number;
}

function faceX(u: Unit, idx: number): number {
  return u.x + idx * (FACE_W + IN_GAP);
}

function centreOf(u: Unit, idx: number): Pt {
  return { x: faceX(u, idx) + FACE_W / 2, y: u.y + LINE_Y };
}

function radiusOf(u: Unit, idx: number, rootId: string): number {
  return u.members[idx].id === rootId ? R_ROOT : R_FACE;
}

function svgLine(parent: SVGElement, a: Pt, b: Pt, cls: string): void {
  const el = document.createElementNS(SVG_NS, 'line');
  el.setAttribute('x1', String(a.x));
  el.setAttribute('y1', String(a.y));
  el.setAttribute('x2', String(b.x));
  el.setAttribute('y2', String(b.y));
  el.setAttribute('class', cls);
  parent.appendChild(el);
}

function svgKnot(parent: SVGElement, at: Pt, status: TreeUnion['status']): void {
  const r = status === 'concubine' ? 3.6 : 5;
  const ring = document.createElementNS(SVG_NS, 'circle');
  ring.setAttribute('cx', String(at.x));
  ring.setAttribute('cy', String(at.y));
  ring.setAttribute('r', String(r));
  ring.setAttribute('class', `hud-knot hud-knot-${status}`);
  parent.appendChild(ring);
  // A marriage that ENDED is marked, not merely faded: a slash through the ring.
  if (status === 'former') {
    svgLine(
      parent,
      { x: at.x - r - 2, y: at.y + r + 2 },
      { x: at.x + r + 2, y: at.y - r - 2 },
      'hud-knot-slash',
    );
  }
}

/* --------------------------------------------------------------- captions */

/** `b. 1047` for the living, `1020–1063` for the dead, nothing when unknown. */
function yearsLine(s: Soul): string {
  const born = yearOf(s.dob);
  const died = yearOf(s.died);
  if (s.deceased) {
    if (born && died) return `${born}–${died}`;
    if (died) return `d. ${died}`;
    if (born) return `b. ${born} †`;
    return '';
  }
  return born ? `b. ${born}` : '';
}

function genderWord(female: boolean, f: string, m: string): string {
  return female ? f : m;
}

function birthWord(s: Soul): string {
  return s.litter >= 3 ? 'triplet' : 'twin';
}

/**
 * Who this soul was born WITH, on this chart: the other souls of the same
 * womb and the same birthdate. A sibling shares its mother with the root, so
 * the root is a birth-mate when their dates match; children (and a child's
 * children) are tallied under the parent they hang off.
 *
 * "twin" on a card used to read as the ROOT'S twin whoever it was beside — a
 * sister born with her sister looked like the lord's own (2026-09-29). So the
 * chart now says WHOSE twin: the root's ("your twin sister") or another's
 * ("your sister, a twin with Hilda").
 */
function birthMates(s: Soul, root: Soul, souls: Map<string, Soul>): Soul[] {
  if (!s.dob) return [];
  const mates: Soul[] = [];
  if (s.rel === 'sibling' && root.dob === s.dob) mates.push(root);
  for (const o of souls.values()) {
    if (o.id !== s.id && o.rel === s.rel && o.via === s.via && o.dob === s.dob) mates.push(o);
  }
  return mates;
}

const firstName = (n: string): string => n.split(' ')[0] || n;

const joinNames = (names: string[]): string =>
  names.length <= 1 ? (names[0] ?? '') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;

/**
 * The relation, in words a person would say — for the tooltip, and only there.
 *
 * A chart that writes the relation under every face stops being a chart. But
 * "who IS this?" is the one question a pedigree must answer on demand, so the
 * answer hangs on hover: "your brother's wife", "your father's father".
 */
function relPhrase(s: Soul, root: Soul, souls: Map<string, Soul>, youId?: string): string {
  const rootIsYou = !!youId && youId === root.id;
  const owner = rootIsYou ? 'your' : `${root.name}’s`;
  const f = isFemale(s.gender);
  const viaSoul = s.via ? (souls.get(s.via) ?? null) : null;
  const viaWord = (fallbackFemale: boolean, fem: string, masc: string): string =>
    genderWord(viaSoul ? isFemale(viaSoul.gender) : fallbackFemale, fem, masc);

  switch (s.rel) {
    case 'self':
      return rootIsYou ? 'you' : root.name;
    case 'parent':
      return `${owner} ${genderWord(f, 'mother', 'father')}`;
    case 'grandparent':
      return `${owner} ${viaWord(false, 'mother', 'father')}’s ${genderWord(f, 'mother', 'father')}`;
    case 'spouse':
      return `${owner} ${genderWord(f, 'wife', 'husband')}`;
    case 'widow':
      return `${owner} ${genderWord(f, 'widow', 'widower')}`;
    case 'betrothed': {
      // The minor fence: a child (or a soul of unknown years) is promised by
      // the houses, never anyone's "betrothed".
      const minor = (a: number | null): boolean => a === null || a < ROMANCE_MIN;
      if (minor(s.age) || minor(root.age)) {
        return `promised by the houses to ${rootIsYou ? 'you' : root.name}`;
      }
      return `${owner} betrothed`;
    }
    case 'concubine':
      return `${owner} concubine`;
    case 'patron':
      return `${owner} patron`;
    case 'sibling': {
      const sib = genderWord(f, 'sister', 'brother');
      if (!s.twin) return `${owner} ${sib}`;
      // Born with the root: the root's own twin (or triplet). Otherwise a twin
      // of another sibling — say WHOSE, so it cannot be read as the root's.
      if (root.dob && s.dob === root.dob) return `${owner} ${birthWord(s)} ${sib}`;
      const mates = birthMates(s, root, souls).map((m) => m.name);
      const a = birthWord(s) === 'triplet' ? 'a triplet' : 'a twin';
      return mates.length ? `${owner} ${sib}, ${a} with ${joinNames(mates)}` : `${owner} ${sib}, ${a}`;
    }
    case 'sibling_spouse':
      return `${owner} ${viaWord(false, 'sister', 'brother')}’s ${genderWord(f, 'wife', 'husband')}`;
    case 'child':
      return `${owner} ${genderWord(f, 'daughter', 'son')}`;
    case 'child_spouse':
      return `${owner} ${viaWord(false, 'daughter', 'son')}’s ${genderWord(f, 'wife', 'husband')}`;
    case 'grandchild':
      return `${owner} ${viaWord(false, 'daughter', 'son')}’s ${genderWord(f, 'daughter', 'son')}`;
    default:
      return owner;
  }
}

/* ------------------------------------------------------------------ build */

/**
 * Fit a drawn chart into the width it has been given: scale it down as far as
 * 0.6, and let the host scroll for whatever is still too wide. Below 0.6 the
 * names stop being readable, and an unreadable chart is worse than a scrolled
 * one.
 */
export function fitChartToWidth(
  chart: HTMLElement,
  availWidth: number,
  availHeight?: number,
  floor = 0.6,
): number {
  const w = chart.offsetWidth || parseFloat(chart.style.width) || 0;
  const h = chart.offsetHeight || parseFloat(chart.style.height) || 0;
  if (availHeight !== undefined && availHeight > 0) {
    if (!w || !availWidth || !chart.offsetHeight) {
      chart.style.transform = '';
      chart.style.transformOrigin = '';
      chart.style.marginRight = '';
      chart.style.marginBottom = '';
      return 1;
    }
    const widthScale = availWidth / w;
    const raw = Math.min(widthScale, availHeight / chart.offsetHeight, 1);
    if (raw >= 1) {
      chart.style.transform = '';
      chart.style.transformOrigin = '';
      chart.style.marginRight = '';
      chart.style.marginBottom = '';
      return 1;
    }
    const scale = Math.max(floor, raw);
    chart.style.transform = `scale(${scale})`;
    chart.style.marginBottom = `${Math.round(h * (scale - 1))}px`;
    if (widthScale >= 1) {
      // Height-limited only: the unscaled box already fits the band, so let
      // the stylesheet's auto margins centre it and shrink about the centre —
      // a top-left origin with a negative right margin left the chart
      // hugging the right of the chronicle's band.
      chart.style.transformOrigin = 'top center';
      chart.style.marginRight = '';
    } else {
      chart.style.transformOrigin = 'top left';
      chart.style.marginRight = `${Math.round(w * (scale - 1))}px`;
    }
    return scale;
  }
  if (!w || !availWidth || w <= availWidth) {
    chart.style.transform = '';
    chart.style.transformOrigin = '';
    chart.style.marginRight = '';
    chart.style.marginBottom = '';
    return 1;
  }
  const scale = Math.max(floor, availWidth / w);
  chart.style.transformOrigin = 'top left';
  chart.style.transform = `scale(${scale})`;
  // A transform does not shrink the box the parent scrolls, so take the
  // difference back by hand or the panel scrolls over empty air.
  chart.style.marginRight = `${Math.round(w * (scale - 1))}px`;
  chart.style.marginBottom = `${Math.round(h * (scale - 1))}px`;
  return scale;
}

const panInstalled = new WeakSet<HTMLElement>();

/**
 * Enable click-and-drag panning on a chart scroller element.
 */
export function enableChartPan(scroller: HTMLElement): void {
  if (panInstalled.has(scroller)) return;
  panInstalled.add(scroller);

  scroller.style.cursor = 'grab';

  let isDown = false;
  let startX = 0;
  let startY = 0;
  let startScrollLeft = 0;
  let startScrollTop = 0;
  let lastX = 0;
  let lastY = 0;
  let moved = 0;
  let activePointerId: number | null = null;

  scroller.addEventListener('pointerdown', (e: PointerEvent) => {
    if (e.button !== 0) return;
    isDown = true;
    activePointerId = e.pointerId;
    startX = e.clientX;
    startY = e.clientY;
    lastX = e.clientX;
    lastY = e.clientY;
    startScrollLeft = scroller.scrollLeft;
    startScrollTop = scroller.scrollTop;
    moved = 0;
    scroller.style.cursor = 'grabbing';
    // NO pointer capture here. A captured pointer makes the browser deliver
    // the `click` to the CAPTURING element, not to whatever sits under the
    // finger — so capturing on every press silently ate every face's click
    // and left the chart a picture you could only drag. Capture is taken
    // below, once the pointer has moved far enough to be a drag and not a
    // press; a plain press-and-release never captures, and its click lands
    // on the face as it always did.
  });

  scroller.addEventListener('pointermove', (e: PointerEvent) => {
    if (!isDown || (activePointerId !== null && e.pointerId !== activePointerId)) return;
    moved += Math.hypot(e.clientX - lastX, e.clientY - lastY);
    lastX = e.clientX;
    lastY = e.clientY;
    if (moved > 4 && !scroller.hasPointerCapture(e.pointerId)) {
      try {
        scroller.setPointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
    // The pointer moves in screen px, the scroller in its zoomed units: the
    // chart ran away at twice the cursor's speed at scale 2 (bug inbox 10-21).
    const z = zoomOf(scroller);
    scroller.scrollLeft = startScrollLeft - (e.clientX - startX) / z;
    scroller.scrollTop = startScrollTop - (e.clientY - startY) / z;
  });

  const endDrag = (e: PointerEvent) => {
    if (!isDown || (activePointerId !== null && e.pointerId !== activePointerId)) return;
    isDown = false;
    activePointerId = null;
    scroller.style.cursor = 'grab';
    try {
      if (scroller.hasPointerCapture(e.pointerId)) {
        scroller.releasePointerCapture(e.pointerId);
      }
    } catch {
      // ignore
    }
    if (moved > 4) {
      const swallowClick = (clickEvent: MouseEvent) => {
        clickEvent.stopPropagation();
        clickEvent.preventDefault();
      };
      scroller.addEventListener('click', swallowClick, { capture: true, once: true });
      setTimeout(() => {
        scroller.removeEventListener('click', swallowClick, { capture: true });
      }, 50);
    }
  };

  scroller.addEventListener('pointerup', endDrag);
  scroller.addEventListener('pointercancel', endDrag);
}

export function renderFamilyTree(
  host: HTMLElement,
  data: FamilyTreePayload,
  opts: FamilyTreeOpts,
): void {
  host.replaceChildren();
  const rootRow = data.root;
  const rootIsPlayer = !!opts.youId && opts.youId === rootRow.id;
  const emptyCls = opts.emptyClass ?? 'hud-empty';

  if (data.veiled) {
    host.appendChild(emptyEl('Their kin are not known to you.', emptyCls));
    return;
  }
  if (data.nodes.length === 0) {
    host.appendChild(
      emptyEl(
        rootIsPlayer ? 'You are the last of your line.' : 'The last of their line.',
        emptyCls,
      ),
    );
    return;
  }

  /* --- souls ------------------------------------------------------------ */

  const soulOf = (r: TreeRoot, rel: TreeRel | 'self', via: string | null, twin: boolean, litter: number): Soul => ({
    id: r.id,
    name: r.name,
    named: r.named,
    gender: r.gender,
    dob: r.dob ?? null,
    died: r.died ?? null,
    deceased: r.deceased,
    is_noble: r.is_noble,
    house: r.house ?? null,
    placeholder: !!r.placeholder,
    age: typeof r.age === 'number' ? r.age : null,
    twin,
    litter,
    rel,
    via,
    parents: r.parents ?? [],
    gen: rel === 'self' ? 0 : GEN[rel],
  });

  const souls = new Map<string, Soul>();
  souls.set(rootRow.id, soulOf(rootRow, 'self', null, false, 1));
  for (const n of data.nodes) {
    if (souls.has(n.id)) continue;
    souls.set(n.id, soulOf(n, n.rel, n.via ?? null, !!n.twin, n.litter ?? 2));
  }
  const root = souls.get(rootRow.id) as Soul;

  // A partner takes their partner's generation, whatever their own rel says.
  const unions = unionsFrom(data, souls);
  const partnersOf = new Map<string, TreeUnion[]>();
  for (const u of unions) {
    for (const id of [u.a, u.b]) {
      const list = partnersOf.get(id);
      if (list) list.push(u);
      else partnersOf.set(id, [u]);
    }
  }
  for (const list of partnersOf.values()) list.sort(byUnionDate);
  const otherOf = (u: TreeUnion, id: string): string => (u.a === id ? u.b : u.a);

  /* --- units ------------------------------------------------------------ */

  const claimed = new Set<string>();
  const unitOfMember = new Map<string, { unit: Unit; idx: number }>();
  const allUnits: Unit[] = [];

  /** A chain: the anchor, then every unclaimed partner of theirs, in date order. */
  const chainFrom = (anchorIds: string[], gen: number): Unit | null => {
    const members: Soul[] = [];
    for (const id of anchorIds) {
      const s = souls.get(id);
      if (!s || claimed.has(id)) continue;
      claimed.add(id);
      members.push(s);
    }
    if (!members.length) return null;
    // Partners hang off the FIRST member only — a chart with a knot per partner
    // to one side is how a lord with three wives is drawn on paper.
    const anchor = members[0];
    for (const u of partnersOf.get(anchor.id) ?? []) {
      const other = otherOf(u, anchor.id);
      if (claimed.has(other)) continue;
      const s = souls.get(other);
      if (!s) continue;
      claimed.add(other);
      members.push(s);
    }
    const unit = makeUnit(members, gen);
    for (const [i, m] of members.entries()) {
      m.gen = gen;
      unitOfMember.set(m.id, { unit, idx: i });
    }
    // The gaps: gap i joins the anchor to the partner standing at i+1.
    for (let i = 0; i + 1 < members.length; i++) {
      const u = (partnersOf.get(anchor.id) ?? []).find(
        (cand) => otherOf(cand, anchor.id) === members[i + 1].id,
      );
      unit.gaps.push({
        union: u ?? { a: anchor.id, b: members[i + 1].id, status: 'wed', since: null },
        leftIdx: i,
      });
    }
    allUnits.push(unit);
    return unit;
  };

  const of = (rel: TreeRel): Soul[] =>
    [...souls.values()].filter((s) => s.rel === rel).sort(byBirth);

  const parentSouls = of('parent');
  const siblings = of('sibling');
  const children = of('child');
  const grandchildren = of('grandchild');
  const grandparents = of('grandparent');

  /** Husband to the left, as every printed pedigree draws a couple. */
  const husbandFirst = (a: Soul, b: Soul): number => {
    const ga = isFemale(a.gender) ? 1 : 0;
    const gb = isFemale(b.gender) ? 1 : 0;
    return ga !== gb ? ga - gb : byBirth(a, b);
  };

  // Row −1: the parents, one unit — a couple, or simply two faces side by side.
  const parentUnit = chainFrom([...parentSouls].sort(husbandFirst).map((p) => p.id), -1);

  // Row 0: the siblings in birth order, the root seated in his TRUE place among
  // them (the rule the old renderer got right and must not lose).
  const rowZero: Unit[] = [];
  let seated = false;
  for (const s of siblings) {
    if (!seated && root.dob && (s.dob ?? '9999') > root.dob) {
      const ru = chainFrom([root.id], 0);
      if (ru) rowZero.push(ru);
      seated = true;
    }
    const su = chainFrom([s.id], 0);
    if (su) rowZero.push(su);
  }
  if (!seated) {
    const ru = chainFrom([root.id], 0);
    if (ru) rowZero.push(ru);
  }

  // Row +1 and +2: the children, then their own children.
  const childUnits: Unit[] = [];
  for (const c of children) {
    const cu = chainFrom([c.id], 1);
    if (cu) childUnits.push(cu);
  }
  const grandchildUnits: Unit[] = [];
  for (const g of grandchildren) {
    const gu = chainFrom([g.id], 2);
    if (gu) grandchildUnits.push(gu);
  }

  // Row −2: the grandparents, a unit per couple, remembered by whose they are.
  const gpUnits: { unit: Unit; viaId: string | null }[] = [];
  for (const p of parentSouls) {
    const mine = new Set(parentsOf(p, souls, root.id));
    const ids = grandparents
      .filter((g) => !claimed.has(g.id) && (mine.has(g.id) || g.via === p.id))
      .sort(husbandFirst)
      .map((g) => g.id);
    const gu = chainFrom(ids, -2);
    if (gu) gpUnits.push({ unit: gu, viaId: p.id });
  }
  for (const g of grandparents) {
    if (claimed.has(g.id)) continue;
    const gu = chainFrom([g.id], -2);
    if (gu) gpUnits.push({ unit: gu, viaId: g.via });
  }

  // Anyone the relations did not account for still gets a face, on their row.
  const loose: Unit[] = [];
  for (const s of souls.values()) {
    if (claimed.has(s.id)) continue;
    const u = chainFrom([s.id], s.gen);
    if (u) loose.push(u);
  }

  /* --- who hangs off whom ----------------------------------------------- */

  /** Hang a kid unit under the union of its two parents, or under the one. */
  const hang = (kid: Unit, kidIdx: number): void => {
    const s = kid.members[kidIdx];
    const ps = parentsOf(s, souls, root.id);
    if (!ps.length) return;
    // Both parents shown and standing in one unit → the knot between them.
    for (const pid of ps) {
      const seat = unitOfMember.get(pid);
      if (!seat) continue;
      const mate = ps.find((o) => o !== pid && unitOfMember.get(o)?.unit === seat.unit);
      if (mate) {
        const mateIdx = unitOfMember.get(mate)?.idx ?? -1;
        const gapIdx = seat.unit.gaps.findIndex(
          (g) =>
            (g.union.a === pid && g.union.b === mate) || (g.union.a === mate && g.union.b === pid),
        );
        if (gapIdx >= 0) {
          attach(seat.unit, { kind: 'knot', gapIdx }, kid, kidIdx);
          return;
        }
        // Two parents in one unit but no union between them: hang off the
        // leftmost of the pair rather than dropping the child on the floor.
        const idx = Math.min(seat.idx, mateIdx < 0 ? seat.idx : mateIdx);
        attach(seat.unit, { kind: 'member', idx }, kid, kidIdx);
        return;
      }
    }
    // A known parent only: the drop comes straight down from their own face.
    for (const pid of ps) {
      const seat = unitOfMember.get(pid);
      if (!seat) continue;
      attach(seat.unit, { kind: 'member', idx: seat.idx }, kid, kidIdx);
      return;
    }
  };

  const attachKey = (at: Group['attach']): string =>
    at.kind === 'knot' ? `k${at.gapIdx}` : `m${at.idx}`;

  function attach(parent: Unit, at: Group['attach'], kid: Unit, kidIdx: number): void {
    if (parent === kid) return;
    const key = attachKey(at);
    let g = parent.groups.find((cand) => attachKey(cand.attach) === key);
    if (!g) {
      g = { attach: at, kids: [] };
      parent.groups.push(g);
    }
    if (!g.kids.some((k) => k.unit === kid)) g.kids.push({ unit: kid, memberIdx: kidIdx });
  }

  // Row 0 hangs off the parents; the grandparents hang the parents off
  // themselves; children hang off their couple; grandchildren off theirs.
  for (const u of rowZero) hang(u, 0);
  for (const u of childUnits) hang(u, 0);
  for (const u of grandchildUnits) hang(u, 0);
  for (const { unit, viaId } of gpUnits) {
    if (!viaId) continue;
    const seat = unitOfMember.get(viaId);
    if (!seat) continue;
    const gapIdx = unit.gaps.length ? 0 : -1;
    attach(
      unit,
      gapIdx >= 0 ? { kind: 'knot', gapIdx } : { kind: 'member', idx: 0 },
      seat.unit,
      seat.idx,
    );
  }

  // A unit's groups run left to right across its own faces, so the children of
  // a second wife are laid out to the right of the first wife's — anything else
  // crosses the drop lines over each other.
  const groupPos = (at: Group['attach']): number =>
    at.kind === 'knot' ? at.gapIdx + 0.5 : at.idx;
  for (const u of allUnits) u.groups.sort((a, b) => groupPos(a.attach) - groupPos(b.attach));

  /* --- positions --------------------------------------------------------- */

  // One tree: the parents at the top of it when they are known, else a bodiless
  // root whose children are the whole of row 0.
  const treeRoots: Unit[] = [];
  if (parentUnit) treeRoots.push(parentUnit);
  else treeRoots.push(...rowZero);
  for (const u of loose) if (!treeRoots.includes(u)) treeRoots.push(u);

  const done = new Set<Unit>();
  let cursor = 0;
  for (const u of treeRoots) {
    const w = layoutUnit(u, done);
    shiftUnit(u, cursor, new Set());
    cursor += w + UNIT_GAP;
  }
  // Anything the tree never reached (a sibling with no parents drawn) is still
  // laid out, off to the right, rather than piling up on the origin.
  const gpSet = new Set(gpUnits.map((g) => g.unit));
  for (const u of allUnits) {
    if (done.has(u) || gpSet.has(u)) continue;
    const w = layoutUnit(u, done);
    shiftUnit(u, cursor, new Set());
    cursor += w + UNIT_GAP;
  }

  // The rows, top to bottom, by generation rather than by tree depth.
  const gens = [...new Set(allUnits.map((u) => u.gen))].sort((a, b) => a - b);
  const rowY = new Map<number, number>();
  gens.forEach((g, i) => rowY.set(g, PAD + i * ROW_H));
  for (const u of allUnits) u.y = rowY.get(u.gen) ?? PAD;

  // The grandparents were never in the tree (two couples over one pair of
  // parents is not a tree). Centre each over the parent it made, then sweep.
  for (const { unit, viaId } of gpUnits) {
    const seat = viaId ? unitOfMember.get(viaId) : undefined;
    if (seat) unit.x = faceX(seat.unit, seat.idx) + FACE_W / 2 - unit.width / 2;
  }

  // The guarantee: whatever the tree did, nothing in a row may overlap.
  for (const g of gens) {
    const row = allUnits.filter((u) => u.gen === g).sort((a, b) => a.x - b.x);
    for (let i = 1; i < row.length; i++) {
      const min = row[i - 1].x + row[i - 1].width + UNIT_GAP;
      if (row[i].x < min) row[i].x = min;
    }
  }

  const minX = Math.min(...allUnits.map((u) => u.x));
  for (const u of allUnits) u.x += PAD - minX;
  const width = Math.max(...allUnits.map((u) => u.x + u.width)) + PAD;
  const height = Math.max(...allUnits.map((u) => u.y + NODE_H)) + PAD;

  /* --- draw -------------------------------------------------------------- */

  const chart = document.createElement('div');
  chart.className = 'hud-tree hud-chart';
  chart.style.width = `${Math.round(width)}px`;
  chart.style.height = `${Math.round(height)}px`;

  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', 'hud-chart-lines');
  svg.setAttribute('width', String(Math.round(width)));
  svg.setAttribute('height', String(Math.round(height)));
  svg.setAttribute('viewBox', `0 0 ${Math.round(width)} ${Math.round(height)}`);
  chart.appendChild(svg);

  // Marriage lines and their knots, and the drops to whatever hangs below.
  const knotAt = new Map<Unit, Map<number, Pt>>();
  for (const u of allUnits) {
    const knots = new Map<number, Pt>();
    knotAt.set(u, knots);
    for (const [gi, gap] of u.gaps.entries()) {
      const l = gap.leftIdx;
      const a = centreOf(u, l);
      const b = centreOf(u, l + 1);
      const x1 = a.x + radiusOf(u, l, root.id) + 3;
      const x2 = b.x - radiusOf(u, l + 1, root.id) - 3;
      const y = a.y;
      const cls =
        gap.union.status === 'concubine' ? 'hud-chart-line hud-chart-line-soft' : 'hud-chart-line';
      svgLine(svg, { x: x1, y }, { x: x2, y }, cls);
      const mid = { x: (x1 + x2) / 2, y };
      svgKnot(svg, mid, gap.union.status);
      knots.set(gi, mid);
    }
  }
  for (const u of allUnits) {
    for (const g of u.groups) {
      if (!g.kids.length) continue;
      const src =
        g.attach.kind === 'knot'
          ? (knotAt.get(u)?.get(g.attach.gapIdx) ?? {
              x: centreOf(u, 0).x,
              y: u.y + NODE_H,
            })
          : { x: centreOf(u, g.attach.idx).x, y: u.y + NODE_H };
      const targets = g.kids.map((k) => ({
        x: faceX(k.unit, k.memberIdx) + FACE_W / 2,
        y: k.unit.y,
      }));
      const topY = Math.min(...targets.map((t) => t.y));
      const barY = topY - BAR_UP;
      const soft = g.attach.kind === 'knot' && u.gaps[g.attach.gapIdx]?.union.status === 'concubine';
      const cls = soft ? 'hud-chart-line hud-chart-line-soft' : 'hud-chart-line';
      svgLine(svg, src, { x: src.x, y: barY }, cls);
      const lo = Math.min(src.x, ...targets.map((t) => t.x));
      const hi = Math.max(src.x, ...targets.map((t) => t.x));
      if (hi - lo > 0.5) svgLine(svg, { x: lo, y: barY }, { x: hi, y: barY }, cls);
      for (const t of targets) svgLine(svg, { x: t.x, y: barY }, { x: t.x, y: t.y }, cls);
    }
  }

  // The faces, over the lines.
  for (const u of allUnits) {
    for (const [i, s] of u.members.entries()) {
      const node = faceNode(s, u, i);
      chart.appendChild(node);
    }
  }

  function faceNode(s: Soul, u: Unit, idx: number): HTMLElement {
    const isRoot = s.id === root.id;
    const el = document.createElement('div');
    // TWO MARKS, NOT ONE. The slide's subject wears the strong mark; the
    // player wears a quieter one of his own, so he can still find himself in
    // a pedigree that is not about him. Keying the glow exclusively on the
    // focus left the reader with no mark at all on someone else's page.
    const isFocus = !!opts.focusId && s.id === opts.focusId;
    const isYou = !!opts.youId && s.id === opts.youId;
    const glowClass =
      (isFocus ? ' hud-tree-focus' : '') + (isYou && !isFocus ? ' hud-tree-you' : '');
    // SIZE FOLLOWS THE FOCUS, not the root. In the chronicle the chart is
    // always rooted on the PLAYER while the slide is about somebody else, so
    // the root's 62px bump made the reader the biggest face on a page that
    // was not about him. With no focus given (the HUD's House panel) the root
    // keeps the bump exactly as before.
    const isBig = opts.focusId ? isFocus : isRoot;
    el.className =
      'hud-tree-card hud-face' +
      (isBig ? ' hud-face-root' : '') +
      (s.deceased ? ' hud-face-dead' : '') +
      (s.named ? '' : ' hud-tree-unnamed') +
      // A soul the world has not written yet. Marked rather than hidden: an
      // absent face reads as a broken chart, a marked one reads as a frontier.
      (s.placeholder ? ' hud-face-unwritten' : '') +
      glowClass;
    el.style.left = `${Math.round(faceX(u, idx))}px`;
    el.style.top = `${Math.round(u.y)}px`;
    const rel = relPhrase(s, root, souls, opts.youId);
    el.title = rel;

    const band = document.createElement('div');
    band.className = 'hud-face-port';
    // a veiled card (its name withheld) asks no arms: they would say the house
    band.appendChild(portraitEl(s.id, s.name, s.is_noble, {
      big: true, base: opts.portraitBase, arms: s.named !== false }));
    el.appendChild(band);

    const name = document.createElement('div');
    name.className = 'hud-face-name';
    name.textContent = s.name;
    // TWO KINDS OF "TWIN" (2026-09-29). Born WITH the root wears the small
    // inline badge ("twin" / "triplet") exactly as it always did. A twin of
    // SOMEBODY ELSE ("twin of Hilda") is a different fact and gets its own
    // line under the years: inside the name box it competed with the name for
    // two lines, and a name like "Helga of Briarcliff" already fills both.
    const withRoot = s.rel === 'sibling' && !!root.dob && s.dob === root.dob;
    const mates = s.twin ? birthMates(s, root, souls) : [];
    const others = mates.filter((m) => m.id !== root.id);
    if (s.twin && (withRoot || !others.length)) {
      const twin = document.createElement('span');
      twin.className = 'hud-face-twin';
      twin.textContent = birthWord(s);
      twin.title = withRoot
        ? `born with ${opts.youId === root.id ? 'you' : root.name}`
        : birthWord(s) === 'triplet' ? 'a triplet' : 'a twin';
      name.appendChild(document.createTextNode(' '));
      name.appendChild(twin);
    }
    el.appendChild(name);

    const years = yearsLine(s);
    if (years) {
      const y = document.createElement('div');
      y.className = 'hud-face-years';
      y.textContent = years;
      el.appendChild(y);
    }

    if (s.twin && !withRoot && others.length) {
      const note = document.createElement('div');
      note.className = 'hud-face-twinof';
      // One mate is named ("twin of Hilda"); more than one is a count, because
      // the names would not fit — they ride the tooltip whole.
      note.textContent =
        others.length === 1 ? `${birthWord(s)} of ${firstName(others[0].name)}` : `one of ${s.litter}`;
      note.title = `${birthWord(s) === 'triplet' ? 'a triplet' : 'a twin'} with ${joinNames(others.map((m) => m.name))}`;
      el.appendChild(note);
    }

    // The relation in words, when the host asked for it. The root's own face
    // says "You" and only when the root IS the player: captioning a stranger's
    // chart with that soul's own name under their own face says nothing.
    if (opts.captions) {
      const caption = isRoot ? (rootIsPlayer ? 'You' : '') : rel;
      if (caption) {
        const r = document.createElement('div');
        r.className = 'hud-face-rel';
        r.textContent = caption;
        el.appendChild(r);
      }
    }

    // The player's own face opens nothing UNLESS the host says it has a card
    // of the lord to show (`selfOpens`) — a dead link reads as a broken one,
    // and most hosts have none. The focus node is inert either way: on the
    // dossier path it merely reopens the card already on screen.
    const clickable = !(
      (opts.youId && s.id === opts.youId && !opts.selfOpens) ||
      (opts.focusId && s.id === opts.focusId)
    );
    if (clickable) {
      el.setAttribute('role', 'button');
      el.tabIndex = 0;
      el.addEventListener('click', () => opts.onOpen(s.id));
      el.addEventListener('keydown', (e: KeyboardEvent) => {
        if (e.key !== 'Enter' && e.key !== ' ') return;
        e.preventDefault();
        opts.onOpen(s.id);
      });
    }
    return el;
  }

  if (opts.mode === 'lightbox') {
    host.appendChild(chart);
  } else {
    const scroll = document.createElement('div');
    scroll.className = 'hud-chart-scroll';
    scroll.appendChild(chart);
    host.appendChild(scroll);
    // The scroller this function MAKES is the one that must drag, so it is
    // wired here rather than left to each host to remember. The HUD's House
    // panel never did remember, and its chart was the only one in the game
    // you could not pull sideways. `enableChartPan` guards itself with a
    // WeakSet, so the intro and the dossier calling it again cost nothing.
    enableChartPan(scroll);
  }
}
