import { Matrix, TransformNode, Vector3 } from '@babylonjs/core';
import type { Observer, PointerInfoPre, Scene } from '@babylonjs/core';
import type { AdvancedDynamicTexture, TextBlock } from '@babylonjs/gui';
import { effectiveUiScale } from '../../../core/settings';
import { LABEL_STYLES, makeWorldLabel } from '../../labels';

/**
 * THE PLACE NAMES, NEVER ON TOP OF EACH OTHER (design C: "labels de-clutter").
 *
 * The old county map hung every name on its own anchor and let them fall
 * where they fell: in an old world every landmark stands on the castle, and
 * "WATCHTOWER RUIN", "SALT PANS" and the castle's own name printed over one
 * another as WATCSALTPANSRUIN. Here every name is laid out in SCREEN space
 * each time the view moves: projected, measured, and placed in order of
 * importance — the county's castles and towns first, then villages, inns,
 * mines and tolls, then the landmarks, then the open country's points — and a
 * name whose box would overlap one already placed is simply not shown. The
 * minor ranks show only when the camera is close enough for them to matter.
 *
 * A place can carry a STACK: the structures that stand inside it (the old
 * worlds' landmarks at the castle, user decision 4 — drawn as data says, no
 * model of their own) are listed as small lines, one each, when the camera is
 * close, and each line is a button (its card, or its door). The lines hang
 * BESIDE the place's model, clear of the circle where a click picks it —
 * never over it: a line is a pointer blocker, and one printed over a castle's
 * roof swallowed the clicks meant to descend into the castle. Left clicks
 * only; a right-click passes through to the map's own menu (which lists the
 * stack too).
 */

export interface PlaceLabelSpec {
  id: string;
  text: string;
  x: number;
  y: number;
  z: number;
  /** 0 the county's castles and towns; 1 villages; 2 inns, mines, tolls and
   *  the neighbouring counties; 3 landmarks; 4 the open country's points. */
  rank: number;
  style: 'place' | 'minor' | 'duchy';
  /** Shown only while the camera's radius is under this. */
  maxRadius?: number;
  /** The structures standing inside the place, listed beside its model. */
  stack?: { id: string; text: string; onClick: () => void }[];
  /** The place's model, as a click picks it: its world radius and the height
   *  of the pick point (the stack hangs clear of it; others' stacks keep off it). */
  body?: { radius: number; y: number };
}

interface Entry {
  spec: PlaceLabelSpec;
  anchor: TransformNode;
  main: TextBlock;
  lines: TextBlock[];
  w: number;
  lineW: number[];
  font: number;
  lineFont: number;
  shown: boolean;
  linesShown: boolean;
  /** Where it was last laid out (render px). */
  sx: number;
  sy: number;
  /** Why it is hidden (the look bench's report). */
  why: string;
}

/** The camera radius under which a place's stack is listed. */
const STACK_RADIUS = 60;
/** Clear space kept round every name, px. */
const PAD = 5;
/** Line height of a stack line, in its font sizes. */
const LINE_GAP = 1.35;
/** The least a place's pick circle is, px (places.at()'s own slop). */
const PICK_MIN_PX = 10;
/** How far, in the model's drawn radii, a stack hangs from its host's centre,
 *  and how far another place's stack keeps from a place it does not belong to. */
const HOST_CLEAR = 1.25;
const NEIGHBOUR_CLEAR = 1.0;
/** The UI the names keep clear of: every fixed piece of furniture this tier
 *  shows (banner, breadcrumb, clock, weather chip, HUD bar, needs strip,
 *  journey bar, an open dialogue, the parley chip, a place card, the map's
 *  context menu, the trip planner's dock, the idle monitor). A name half under
 *  one of them is clipped, not read. */
const UI_ZONES =
  '.tier-banner, .breadcrumb, .sky-chip, .hud-clock, .hud-bar, .hud-needs, .journey-bar, .place-card, .dialogue-panel, .parley-chip, .ctx-menu, .route-dock, .idle-mon, .idle-mon-chip';
/** How often the furniture's rects are read to see whether any moved, ms. */
const ZONE_POLL_MS = 120;

/** A model's pick circle on screen (render px). */
interface Disc {
  id: string;
  x: number;
  y: number;
  r: number;
}

function boxHitsDisc(b: [number, number, number, number], d: Disc): boolean {
  const nx = Math.max(b[0], Math.min(d.x, b[2]));
  const ny = Math.max(b[1], Math.min(d.y, b[3]));
  return Math.hypot(nx - d.x, ny - d.y) < d.r;
}

let measureCtx: CanvasRenderingContext2D | null = null;
function measure(text: string, px: number): number {
  measureCtx ??= document.createElement('canvas').getContext('2d');
  if (!measureCtx) return text.length * px * 0.72;
  measureCtx.font = `${px}px Cinzel, serif`;
  return measureCtx.measureText(text.toUpperCase()).width;
}

export class PlaceLabels {
  private readonly entries = new Map<string, Entry>();
  private readonly obs: Observer<Scene>;
  private readonly pre: Observer<PointerInfoPre>;
  private lastKey = '';
  private lastAt = 0;
  private dirty = true;
  /** The UI's rects when the names were last laid out, and when they were last read. */
  private zoneKey = '';
  private zoneAt = 0;
  /** The UI's DOM changed since they were last read (a card, the banner, a panel). */
  private zoneStirred = true;
  private readonly watch: MutationObserver | null;
  /** What each name was added with (sync() re-adds only what changed). */
  private readonly sigs = new Map<string, string>();

  constructor(
    private readonly scene: Scene,
    private readonly gui: AdvancedDynamicTexture,
  ) {
    this.obs = scene.onBeforeRenderObservable.add(() => this.update());
    // A stack line blocks the pointer from the map beneath it (so a left click
    // on it does not also tap the map) — but only for the left button: a
    // right-click goes through to the map's menu. The GUI reads the flag while
    // it picks, so it is set first, per event, before the GUI's own observer.
    this.pre = scene.onPrePointerObservable.add((pi) => {
      const block = (pi.event as PointerEvent).button !== 2;
      for (const e of this.entries.values()) for (const l of e.lines) l.isPointerBlocker = block;
    }, undefined, true);
    window.addEventListener('sovereign:settings', this.remeasure);
    window.addEventListener('resize', this.remeasure);
    // The furniture the names keep clear of is the UI's DOM: when it changes
    // (the banner rewritten, a card opened, a panel shown or hidden) the
    // next frame reads its rects again.
    this.watch =
      typeof MutationObserver === 'undefined'
        ? null
        : new MutationObserver(() => {
            this.zoneStirred = true;
          });
    this.watch?.observe(document.body, { attributes: true, attributeFilter: ['style', 'class', 'hidden'], childList: true, subtree: true, characterData: true });
    // Widths are measured in Cinzel: measured before the face has loaded they
    // are the fallback serif's, and every box is the wrong size.
    try {
      void document.fonts?.load('14px Cinzel').then(() => {
        if (!this.gone) this.remeasure();
      });
    } catch {
      /* no font loading API: the fallback's widths stand */
    }
  }

  private gone = false;

  private readonly remeasure = () => {
    for (const e of this.entries.values()) this.measureEntry(e);
    this.dirty = true;
  };

  add(spec: PlaceLabelSpec): void {
    this.remove(spec.id);
    const anchor = new TransformNode(`placeLabel:${spec.id}`, this.scene);
    anchor.position.set(spec.x, spec.y, spec.z);
    const style = LABEL_STYLES[spec.style];
    const main = makeWorldLabel(this.gui, `placeLabel:${spec.id}`, spec.text, style);
    main.linkWithMesh(anchor);
    main.isHitTestVisible = false;
    main.isVisible = false;
    const lines: TextBlock[] = [];
    for (const [i, s] of (spec.stack ?? []).entries()) {
      const t = makeWorldLabel(this.gui, `placeLabel:${spec.id}:${i}`, `· ${s.text}`, {
        fontSize: 11,
        color: '#E8DDB8',
        alpha: 0.92,
      });
      t.linkWithMesh(anchor);
      t.isVisible = false;
      // A TextBlock is 100% x 100% of the screen unless told otherwise: a
      // pointer-blocking one that size would swallow every hover and click
      // on the map. Sized to its words, it blocks only itself.
      t.resizeToFit = true;
      t.isPointerBlocker = true;
      t.hoverCursor = 'pointer';
      t.onPointerEnterObservable.add(() => {
        t.color = '#E8C95C';
      });
      t.onPointerOutObservable.add(() => {
        t.color = '#E8DDB8';
      });
      t.onPointerUpObservable.add((c) => {
        // the left button only (buttonIndex: 0 left, 2 right)
        if ((c as { buttonIndex?: number }).buttonIndex === 0) s.onClick();
      });
      lines.push(t);
    }
    const e: Entry = { spec, anchor, main, lines, w: 0, lineW: [], font: 0, lineFont: 0, shown: false, linesShown: false, sx: 0, sy: 0, why: 'new' };
    this.measureEntry(e);
    this.entries.set(spec.id, e);
    this.dirty = true;
  }

  remove(id: string): void {
    const e = this.entries.get(id);
    if (!e) return;
    e.main.dispose();
    for (const l of e.lines) l.dispose();
    e.anchor.dispose();
    this.entries.delete(id);
    this.sigs.delete(id);
    this.dirty = true;
  }

  /** Make the names exactly these: add the new, replace the changed, remove
   *  the rest (a place that gained a host, a land that was swapped). A name
   *  that has not changed is left alone, laid out as it was. */
  sync(specs: PlaceLabelSpec[]): void {
    const keep = new Set<string>();
    for (const s of specs) {
      keep.add(s.id);
      const sig = `${s.text}|${s.x.toFixed(2)}|${s.y.toFixed(2)}|${s.z.toFixed(2)}|${s.rank}|${s.style}|${s.maxRadius ?? ''}|${s.body ? `${s.body.radius.toFixed(2)}/${s.body.y.toFixed(2)}` : ''}|${(s.stack ?? []).map((t) => `${t.id}:${t.text}`).join(',')}`;
      if (this.sigs.get(s.id) === sig && this.entries.has(s.id)) continue;
      this.add(s);
      this.sigs.set(s.id, sig);
    }
    for (const id of [...this.entries.keys()]) if (!keep.has(id)) this.remove(id);
  }

  /** Take every name down. */
  clear(): void {
    for (const id of [...this.entries.keys()]) this.remove(id);
  }

  /** What is on show now, and where (the look bench reads it). */
  report(): { text: string; rank: number; shown: boolean; lines: boolean; at: [number, number]; why: string }[] {
    return [...this.entries.values()].map((e) => ({
      text: e.spec.text,
      rank: e.spec.rank,
      shown: e.shown,
      lines: e.linesShown,
      at: [Math.round(e.sx), Math.round(e.sy)],
      why: e.why,
    }));
  }

  dispose(): void {
    this.gone = true;
    this.scene.onBeforeRenderObservable.remove(this.obs);
    this.scene.onPrePointerObservable.remove(this.pre);
    window.removeEventListener('sovereign:settings', this.remeasure);
    window.removeEventListener('resize', this.remeasure);
    this.watch?.disconnect();
    for (const id of [...this.entries.keys()]) this.remove(id);
  }

  private measureEntry(e: Entry): void {
    const scale = effectiveUiScale();
    e.font = LABEL_STYLES[e.spec.style].fontSize * scale;
    e.lineFont = 11 * scale;
    e.w = measure(e.spec.text, e.font) + 8 * scale;
    e.lineW = (e.spec.stack ?? []).map((s) => measure(`· ${s.text}`, e.lineFont) + 8 * scale);
    e.main.linkOffsetY = -Math.round(e.font * 0.55);
    // (the stack lines are placed by update(), beside the model, each layout)
  }

  private update(): void {
    const cam = this.scene.activeCamera;
    if (!cam || this.entries.size === 0) return;
    const now = performance.now();
    // The furniture the names keep clear of comes and goes on its own (a card
    // opens, the banner is rewritten, a panel slides in): the camera does not
    // move for any of it, so read its rects now and then and lay the names
    // out again when one has moved. (Waiting for the once-a-second refresh
    // let a name print over the banner, or an opened card, for up to a second.)
    if (this.zoneStirred || now - this.zoneAt >= ZONE_POLL_MS) {
      this.zoneStirred = false;
      this.zoneAt = now;
      const key = this.zoneSignature();
      if (key !== this.zoneKey) {
        this.zoneKey = key;
        this.dirty = true;
      }
    }
    // This frame's camera, not the scene's transform (that is last frame's
    // until the render updates it: a label laid out on it lags a move and,
    // once the camera stops, never catches up).
    const transform = cam.getViewMatrix(true).multiply(cam.getProjectionMatrix(true));
    const key = Array.from(transform.m, (v) => v.toFixed(4)).join(',');
    // (and once a second regardless: the UI the names keep clear of comes and goes)
    if (!this.dirty && key === this.lastKey && now - this.lastAt < 1000) return;
    if (!this.dirty && now - this.lastAt < 60) return;
    this.lastKey = key;
    this.lastAt = now;
    this.dirty = false;
    const engine = this.scene.getEngine();
    const w = engine.getRenderWidth();
    const h = engine.getRenderHeight();
    const vp = cam.viewport.toGlobal(w, h);
    const radius = (cam as { radius?: number }).radius ?? 100;
    const p = new Vector3();
    const id = Matrix.Identity();
    const camPos = cam.globalPosition;
    const ppu1 = h / 2 / Math.tan((cam.fov || 0.8) / 2);
    /** A place's model on screen: `k` times its drawn radius (places.at() picks
     *  inside 0.8 of it; the model's own silhouette runs wider than that, most
     *  of all a walled castle seen from the front), never under PICK_MIN_PX. */
    const discOf = (e: Entry, k: number): Disc | null => {
      const b = e.spec.body;
      if (!b) return null;
      p.set(e.spec.x, b.y, e.spec.z);
      const q = Vector3.Project(p, id, transform, vp);
      if (q.z <= 0 || q.z >= 1) return null;
      const dist = Math.max(Vector3.Distance(camPos, p), 1e-3);
      return { id: e.spec.id, x: q.x, y: q.y, r: Math.max(PICK_MIN_PX, (b.radius * ppu1 * k) / dist) };
    };
    const cands: { e: Entry; sx: number; sy: number; d: number }[] = [];
    for (const e of this.entries.values()) {
      const s = e.spec;
      let ok = !(s.maxRadius !== undefined && radius > s.maxRadius);
      let sx = 0;
      let sy = 0;
      if (ok) {
        p.set(s.x, s.y, s.z);
        const q = Vector3.Project(p, id, transform, vp);
        ok = q.z > 0 && q.z < 1 && q.x > 0 && q.x < w && q.y > 0 && q.y < h;
        sx = q.x;
        sy = q.y;
        e.why = ok ? '' : `off (${q.x.toFixed(0)}, ${q.y.toFixed(0)}, ${q.z.toFixed(4)})`;
      } else {
        e.why = 'zoom';
      }
      if (!ok) {
        this.show(e, false, false);
        continue;
      }
      cands.push({ e, sx, sy, d: Math.hypot(sx - w / 2, sy - h / 2) });
    }
    cands.sort((a, b) => a.e.spec.rank - b.e.spec.rank || a.d - b.d);
    const boxes: [number, number, number, number][] = [];
    const owners: string[] = [];
    // The screen's own furniture is never written over: the banner, the
    // breadcrumb, the clock, the HUD, the journey bar, an open card.
    const canvas = engine.getRenderingCanvas();
    if (canvas) {
      const cr = canvas.getBoundingClientRect();
      const kx = w / (cr.width || w);
      const ky = h / (cr.height || h);
      for (const { el, r } of this.zones()) {
        boxes.push([(r.left - cr.left) * kx, (r.top - cr.top) * ky, (r.right - cr.left) * kx, (r.bottom - cr.top) * ky]);
        owners.push(el.className);
      }
    }
    this.zoneKey = this.zoneSignature();
    const hits = (b: [number, number, number, number]) =>
      boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]);
    // every model on screen (read only when a stack is about to be placed)
    let discs: Disc[] | null = null;
    const allDiscs = () => (discs ??= cands.map((c) => discOf(c.e, NEIGHBOUR_CLEAR)).filter((x): x is Disc => x !== null));
    for (const { e, sx, sy } of cands) {
      e.sx = sx;
      e.sy = sy;
      const top = sy - e.font * 1.1 - PAD;
      const main: [number, number, number, number] = [sx - e.w / 2 - PAD, top, sx + e.w / 2 + PAD, sy];
      // fully on screen, or not shown (a name half off the edge is clipped, not read)
      if (sx - e.w / 2 < 0 || sx + e.w / 2 > w || sy - e.font * 1.1 < 0 || sy > h) {
        e.why = 'clipped by the screen edge';
        this.show(e, false, false);
        continue;
      }
      const hit = boxes.findIndex((o) => main[0] < o[2] && main[2] > o[0] && main[1] < o[3] && main[3] > o[1]);
      if (hit >= 0) {
        e.why = `overlaps ${owners[hit]}`;
        this.show(e, false, false);
        continue;
      }
      e.why = '';
      owners.push(e.spec.text);
      boxes.push(main);
      let lines = false;
      const me = e.lines.length && radius < STACK_RADIUS ? discOf(e, HOST_CLEAR) : null;
      if (me) {
        // The stack hangs beside the model, on the side with room: clear of its
        // pick circle, the furniture, the names already placed and every OTHER
        // model's circle (a line blocks the pointer, so it must not sit on a
        // neighbour either). No room on either side: no stack (the hover line
        // and the right-click menu list it still).
        const lw = Math.max(...e.lineW);
        const lh = e.lineFont * LINE_GAP;
        const colH = e.lines.length * lh;
        const colTop = me.y - colH / 2;
        for (const side of [1, -1]) {
          const left = side > 0 ? me.x + me.r + PAD : me.x - me.r - PAD - lw;
          const group: [number, number, number, number] = [left - PAD, colTop - PAD, left + lw + PAD, colTop + colH + PAD];
          if (group[0] < 0 || group[2] > w || group[1] < 0 || group[3] > h) continue;
          if (hits(group)) continue;
          if (allDiscs().some((d) => d.id !== e.spec.id && boxHitsDisc(group, d))) continue;
          boxes.push(group);
          owners.push(`${e.spec.text} (stack)`);
          e.lines.forEach((l, i) => {
            l.linkOffsetX = Math.round(left + lw / 2 - sx);
            l.linkOffsetY = Math.round(colTop + (i + 0.5) * lh - sy);
          });
          lines = true;
          break;
        }
      }
      this.show(e, true, lines);
    }
  }

  /** The screen's furniture that is showing now, with its client rect. */
  private zones(): { el: HTMLElement; r: DOMRect }[] {
    const out: { el: HTMLElement; r: DOMRect }[] = [];
    for (const el of document.querySelectorAll<HTMLElement>(UI_ZONES)) {
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2 || getComputedStyle(el).visibility === 'hidden') continue;
      out.push({ el, r });
    }
    return out;
  }

  /** Where the furniture is, as one string (the layout reruns when it changes). */
  private zoneSignature(): string {
    return this.zones()
      .map(({ r }) => `${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.right)},${Math.round(r.bottom)}`)
      .join(';');
  }

  private show(e: Entry, main: boolean, lines: boolean): void {
    if (e.shown !== main) {
      e.shown = main;
      e.main.isVisible = main;
    }
    if (e.linesShown !== lines) {
      e.linesShown = lines;
      for (const l of e.lines) l.isVisible = lines;
    }
  }
}
