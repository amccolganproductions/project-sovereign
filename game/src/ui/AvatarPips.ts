import { Matrix, Vector3 } from '@babylonjs/core';
import type { AbstractMesh, Observer, Scene, TransformNode } from '@babylonjs/core';
import type { AdvancedDynamicTexture } from '@babylonjs/gui';
import { portraitEl } from './portrait';
import { zoomOf } from './uiZoom';

/**
 * A SMALL FACE INSTEAD OF A NAME.
 *
 * Names floated over every soul the player had met, as Babylon GUI text. In a
 * hall of ten that is ten strings of text competing with the room, and a name
 * is a poor way to answer the question the player is actually asking, which is
 * "who is that" — a face answers it instantly and a name has to be read.
 *
 * So: where a soul has a PAINTED portrait, a small circle of it hangs over
 * them and the text nameplate comes down; the name returns on hover, through
 * the HoverLabel that already exists for exactly that purpose. Where there is
 * no portrait — a stranger, a soul the painters have not reached — nothing
 * changes at all and the text nameplate stands. That is the rule the whole
 * feature turns on, and it is enforced in one place: `onFace`, which fires
 * only when an image genuinely loads.
 *
 * DOM rather than GUI texture, for the same reasons SpeechBubbles is DOM: a
 * crisp circular image with a CSS border costs no VRAM and no draw call, and
 * the projection maths is eight lines.
 *
 * Deliberately SMALL and capped. A crowded room must read as a crowded room,
 * not as a wall of badges.
 */

export interface PipEntry {
  cid: string;
  name: string;
  /** Re-read every frame; return null while hidden (another floor). */
  anchor: () => Vector3 | null;
  /** The node the face hangs over — the same one the nameplate links to. */
  node?: TransformNode | AbstractMesh | null;
  /** Called once if a painted face truly loads — take the nameplate down. */
  onFace?: () => void;
}

interface LivePip {
  el: HTMLElement;
  anchor: () => Vector3 | null;
  faced: boolean;
  /** Last size written, so a still camera writes no style at all. */
  sized: number;
  /** Room this face is taking over the crown (GUI px), 0 while undrawn. */
  lift: number;
}

/**
 * Above this many faces on screen the room is a crowd, not a cast list.
 *
 * The cap counts FACES DRAWN, and it used to count CANDIDATES — which is a
 * different and much worse rule, because at the moment the list is trimmed
 * nobody yet knows who owns a painted portrait. In a full council hall the
 * first fourteen souls in roster order took every slot; the unpainted among
 * them held a slot and showed nothing, and painted souls further down the
 * roster (Sarra and Fiona of Cinderfall, sat at the near table with faces on
 * disk) never so much as requested their portrait, and kept a text nameplate
 * in a hall of faces. So: everyone is OFFERED a pip, and the trimming happens
 * at the last moment on the projected result — the NEAREST faces win, which is
 * also the right answer for a crowd, since the far half of a hall is where you
 * want the clutter to fall away.
 */
const MAX_PIPS = 14;
/**
 * Ceiling on pips OFFERED — the one thing the old cap was genuinely buying is
 * a bound on portrait requests, and a bound is still wanted; it just belongs
 * far above the number of faces a room can show. Each miss is one cheap 404.
 */
const MAX_CANDIDATES = 48;

/**
 * HOW THE PIP SITS OVER THE HEAD, AND HOW BIG IT IS.
 *
 * Both used to be fixed — a metre of world-space lift and a 26px circle — and
 * both were wrong at the ends of the zoom. A gap measured in METRES is a gap
 * that grows in pixels as the camera closes, so leaning in pulled every face
 * up and away from the soul it belonged to; and a circle that never grows is
 * a circle that shrinks against a body filling half the screen.
 *
 * So the anchor is now the crown itself and everything below is measured in
 * SCREEN pixels, off the one honest scale reading available: how many pixels
 * a metre of the world covers at that person's depth. A pip takes a fixed
 * share of the body it belongs to (clamped at both ends, so a distant crowd
 * stays a crowd and a close-up never becomes a badge), and it clears the hood
 * by a gap proportional to itself.
 */
const PIP_MIN_PX = 26;
/**
 * The ceiling, and it is a LATE one on purpose.
 *
 * At 44 a face stopped growing the moment a body was ~220px tall, which is
 * barely leaning in — so at a real close-up the circle read as a pinhead on a
 * soul filling half the screen, sat flat on the hood. The share below is
 * unchanged, so nothing moves at the zooms that were already tuned; all this
 * does is let the growth CONTINUE through the last stretch of the zoom, where
 * the complaint was.
 */
const PIP_MAX_PX = 96;
/** Fraction of an on-screen body's height the face is allowed to take. */
const PIP_OF_BODY = 0.2;
/**
 * ...and the closer the camera, the further the face floats off the crown.
 *
 * The clearance below is a share of the PIP, which grows — but a face that is
 * three times bigger still sat almost on the hood, because the hood grew
 * faster than the gap did. This term is a share of the BODY instead, so the
 * lift keeps pace with the thing it is clearing. It is worth ~2px on a distant
 * crowd (invisible, which is right — that spacing was already correct) and
 * tens of pixels on a close-up.
 */
const LIFT_OF_BODY = 0.045;
/** A body, in metres — only ever used to turn pixels-per-metre into a height. */
const BODY_M = 1.75;
/** Clearance over the crown: a touch of air plus a share of the pip itself.
 *  Raised from 3/0.12 once the faces finally landed on the right heads and it
 *  became clear they were grazing the hood — a face wants a little daylight
 *  under it to read as hanging over someone rather than sitting on them.
 *  SpeechBubbles.BUBBLE_LIFT_PX matches the middle of this range, so a bubble
 *  takes the pip's place at the same height while its owner speaks. */
const GAP_PX = 8;
const GAP_OF_PIP = 0.22;

/**
 * ...AND ALL OF THAT IS IN **CSS** PIXELS, WHICH ARE NOT A FIXED SIZE.
 *
 * The launcher runs the game at a device scale factor (130% by default), and
 * raising it does not magnify the page — it SHRINKS the CSS viewport and lets
 * the compositor blow the result back up. So a metre of world covers fewer CSS
 * pixels, `ppm` falls, and every pip slides down onto its own MIN clamp while
 * the bodies it belongs to are drawn visibly larger: faces too small for their
 * souls, sitting a fixed 3px clear of a hood that is no longer 3px away.
 * The clamps and the gap are the only parts of this file that do not derive
 * from `ppm`, so they are the only parts that need telling.
 *
 * Read live rather than captured: a window dragged to a second monitor of
 * another density changes it mid-session.
 */
const cssScale = (): number => (typeof window === 'undefined' ? 1 : window.devicePixelRatio || 1);

/**
 * ...AND THE OVERLAY LIVES INSIDE A ZOOMED BOX.
 *
 * A face projected to x=1157 in a 2648-wide frame was written as 1157px into a
 * box where 1px is 1.4 real pixels, and landed at 1620 — out over the chapel,
 * while the body it belonged to stayed put. That reading now lives in uiZoom,
 * shared with the speech bubbles and (since it opened a hand's width from the
 * cursor at 130% for exactly the same reason) the right-click menu.
 */

export class AvatarPips {
  private readonly layer: HTMLElement;
  private readonly live = new Map<string, LivePip>();
  private scene: Scene | null = null;
  private gui: AdvancedDynamicTexture | null = null;
  private observer: Observer<Scene> | null = null;
  private base = '';

  constructor(parent: HTMLElement) {
    this.layer = document.createElement('div');
    this.layer.className = 'pip-layer';
    parent.appendChild(this.layer);
  }

  setPortraitBase(base: string): void {
    this.base = base;
  }

  /**
   * THE GUI TEXTURE THE NAMEPLATES LIVE ON.
   *
   * Not for drawing — the pip stays DOM — but for its SIZE. Babylon GUI
   * projects a linked control through `camera.viewport.toGlobal(textureW,
   * textureH)`, and this projected through the ENGINE's render size instead.
   * Equal often enough to look right, and not equal in general. The plate has
   * always landed correctly; now the face uses the same denominator.
   */
  bindGui(gui: AdvancedDynamicTexture): void {
    this.gui = gui;
  }

  bindScene(scene: Scene): void {
    this.unbind();
    this.scene = scene;
    this.observer = scene.onAfterRenderObservable.add(() => this.reproject());
    scene.onDisposeObservable.addOnce(() => {
      if (this.scene === scene) this.unbind();
    });
  }

  unbind(): void {
    if (this.scene && this.observer) this.scene.onAfterRenderObservable.remove(this.observer);
    this.scene = null;
    this.observer = null;
    this.clear();
  }

  /**
   * Replace the set of souls wearing a face-pip.
   *
   * Idempotent and diffing: a cid already carrying a pip keeps the SAME
   * element, so a roster refresh never restarts an image fetch or flickers a
   * face that is already on screen. (The room re-reads on every walked minute;
   * rebuilding here would mean re-requesting every portrait every minute.)
   */
  set(entries: PipEntry[]): void {
    if (!this.base) return; // no portrait origin yet — names stand
    const wanted = new Set<string>();
    for (const e of entries.slice(0, MAX_CANDIDATES)) {
      wanted.add(e.cid);
      const had = this.live.get(e.cid);
      if (had) {
        had.anchor = e.anchor; // the wisp may have been rebuilt under us
        if (had.faced) e.onFace?.();
        continue;
      }
      const pip: LivePip = {
        el: document.createElement('div'),
        anchor: e.anchor,
        faced: false,
        sized: 0,
        lift: 0,
      };
      pip.el.className = 'avatar-pip';
      // Probes measure the face against the body it hangs over, and the only
      // thing tying the two together is this id.
      pip.el.dataset.cid = e.cid;
      pip.el.style.visibility = 'hidden';
      const circle = portraitEl(e.cid, e.name, false, {
        base: this.base,
        onlyWithFace: true,
        onFace: () => {
          pip.faced = true;
          pip.el.classList.add('pip-faced');
          e.onFace?.();
        },
      });
      pip.el.appendChild(circle);
      this.layer.appendChild(pip.el);
      this.live.set(e.cid, pip);
    }
    for (const [cid, pip] of [...this.live]) {
      if (wanted.has(cid)) continue;
      pip.el.remove();
      this.live.delete(cid);
    }
  }

  clear(): void {
    for (const pip of this.live.values()) {
      pip.el.remove();
    }
    this.live.clear();
  }


  /** Pin every pip over its soul's head (CSS pixels), exactly as bubbles do. */
  private reproject(): void {
    if (this.live.size === 0) return;
    const scene = this.scene;
    const camera = scene?.activeCamera;
    if (!scene || !camera) return;
    const engine = scene.getEngine();
    const rw = engine.getRenderWidth();
    const rh = engine.getRenderHeight();
    const canvas = engine.getRenderingCanvas();
    const w = canvas?.clientWidth ?? rw;
    const h = canvas?.clientHeight ?? rh;
    // CSS px per physical px. Everything derived from `ppm` already tracks the
    // zoom; the fixed clamps and gap below are divided by this so they keep a
    // constant size ON THE GLASS instead of growing with the scale factor.
    const dpr = cssScale();
    // The zoom the overlay sits in — everything written below is divided
    // by it, so a face lands where it was projected rather than where the
    // UI scale would carry it.
    const uiZoom = zoomOf(this.layer);

    // The GUI texture the nameplates live on. Its own size is the space the
    // trackers report in, and it is NOT always the engine's render size —
    // which is one of the several ways doing this by hand went wrong.
    const guiSize = this.gui?.getSize();
    const gw = guiSize?.width ?? rw;
    const gh = guiSize?.height ?? rh;

    // The camera matrices, and a viewport in the GUI TEXTURE's space — the
    // same two things AdvancedDynamicTexture feeds its own linked controls.
    const xf = camera.getViewMatrix().multiply(camera.getProjectionMatrix(true));
    const vp = camera.viewport.toGlobal(gw, gh);

    // PIXELS PER METRE, without a viewport in it. The size response needs to
    // know how big a metre is on screen; deriving that from a second projected
    // point dragged the same suspect inputs back in. For a perspective camera
    // it is exact arithmetic instead: half the viewport height in pixels over
    // the half-height of the frustum at that distance.
    const camPos = camera.globalPosition;
    const halfTan = Math.tan(
      ((camera as unknown as { fov?: number }).fov ?? 0.8) / 2,
    );

    // Pass one places every face that COULD be drawn and remembers its depth;
    // pass two keeps the nearest MAX_PIPS of them. See the MAX_PIPS note.
    const placed: { el: HTMLElement; depth: number; pip: LivePip }[] = [];

    // PROBE HOOK. A pip needs a painted portrait before it is ever placed, and
    // a probe world has none — which left the one link in this chain that
    // could not be measured. With the flag on, placement runs for a faceless
    // pip too and each result is recorded: the anchor's WORLD position and the
    // screen point actually written. Off by default and free when off.
    const dbg = (window as unknown as { __sovereignPipDebug?: boolean }).__sovereignPipDebug === true;
    const rec: Record<string, unknown> = {};
    if (dbg) (window as unknown as { __sovereignPipPlace?: unknown }).__sovereignPipPlace = rec;

    for (const [cid, pip] of this.live.entries()) {
      // Undrawn until proven otherwise: whoever asks what room the face is
      // taking must get 0 for a face that is not on screen this frame.
      pip.lift = 0;
      // A pip with no face yet is never shown — see the class note.
      if (!pip.faced && !dbg) {
        pip.el.style.visibility = 'hidden';
        continue;
      }
      const world = pip.anchor();
      if (dbg && world) {
        rec[cid] = { world: [world.x, world.y, world.z] };
      }
      if (!world) {
        pip.el.style.visibility = 'hidden';
        continue;
      }
      // PROJECT INTO THE GUI'S OWN VIEWPORT, WHICH IS WHAT THE NAMEPLATE DOES.
      //
      // Babylon GUI projects a linked control through
      // `camera.viewport.toGlobal(<TEXTURE size>, ...)` — the AdvancedDynamic-
      // Texture's size — while this used `engine.getRenderWidth()`. Those two
      // are equal often enough to look right and NOT equal in general: the
      // texture carries its own scale, and on WebGPU it is re-created around a
      // swap-chain that resizes under a device scale factor (the "Destroyed
      // texture used in a submit" the console reports on every launch).
      //
      // Project into the texture's space and rescale to CSS from THAT, and the
      // face lands wherever the plate would. All public API — reading a linked
      // control's private measures was the wrong way to borrow this.
      const p = Vector3.Project(world, Matrix.IdentityReadOnly, xf, vp);
      if (p.z < 0 || p.z > 1) {
        pip.el.style.visibility = 'hidden';
        continue;
      }
      const x = p.x * (w / gw);
      const y = p.y * (h / gh);
      if (x < -40 || x > w + 40 || y < -40 || y > h + 40) {
        pip.el.style.visibility = 'hidden';
        continue;
      }

      const dist = Vector3.Distance(world, camPos);
      const ppm = dist > 0 ? (h * 0.5) / (dist * halfTan) : 0;
      const minPx = PIP_MIN_PX / dpr;
      const maxPx = PIP_MAX_PX / dpr;
      const size = ppm > 0
        ? Math.min(maxPx, Math.max(minPx, ppm * BODY_M * PIP_OF_BODY))
        : minPx;
      // Rounded, and only written when it actually moves — every pip would
      // otherwise dirty its layout on every frame of a slow orbit.
      // Divided by the box's zoom for the same reason the position is: the
      // size came from pixels-per-metre in REAL screen pixels, and must not
      // then be magnified again — a face tracks the body it hangs over, not
      // the chrome around it.
      const px = Math.round(size / uiZoom);
      if (px !== pip.sized) {
        pip.sized = px;
        pip.el.style.setProperty('--pip-size', `${px}px`);
      }

      // The body's height on the glass, in CSS pixels — divided into the box's
      // own units like everything else written below.
      const bodyPx = ppm * BODY_M;
      const gap = GAP_PX / dpr + px * GAP_OF_PIP + (bodyPx * LIFT_OF_BODY) / uiZoom;
      // What the face is occupying over this crown, for anything else that
      // wants to hang there — the hover name steps up over it. GUI-texture
      // pixels, because that is the space a linked GUI control offsets in.
      pip.lift = (gap + px) * uiZoom * (gh / h);
      pip.el.style.visibility = '';
      pip.el.style.transform =
        `translate(-50%, -100%) translate(${(x / uiZoom).toFixed(1)}px, `
        + `${((y - gap * uiZoom) / uiZoom).toFixed(1)}px)`;
      if (dbg) {
        rec[cid] = {
          ...(rec[cid] as object),
          screen: [x, y - gap],
          raw: [p.x, p.y], gui: [gw, gh], css: [w, h],
          render: [rw, rh], ppm, uiZoom,
        };
      }
      // Depth for the crowd cap: plain distance now, which orders the same
      // way the old normalised z did and needs no projection.
      placed.push({ el: pip.el, depth: dist, pip });
    }

    if (placed.length > MAX_PIPS) {
      placed.sort((a, b) => a.depth - b.depth);
      for (let i = MAX_PIPS; i < placed.length; i++) {
        placed[i].el.style.visibility = 'hidden';
        placed[i].pip.lift = 0; // trimmed by the crowd cap: it owns no space
      }
    }
  }

  /**
   * How much room this soul's face is taking over their crown, in GUI-texture
   * pixels — 0 when no face is drawn for them this frame.
   *
   * The hover name asks, so it can step up over the face instead of through
   * it. GUI pixels because that is the space a linked GUI control offsets in,
   * and this class is the only one that knows the conversion.
   */
  liftOf(cid: string): number {
    return this.live.get(cid)?.lift ?? 0;
  }
}
