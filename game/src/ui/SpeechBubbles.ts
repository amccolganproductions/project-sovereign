import { Matrix, Vector3 } from '@babylonjs/core';
import type { Observer, Scene } from '@babylonjs/core';
import { settings } from '../core/settings';
import { DARK_FIGURE_LABEL, isSilhouette, isUnidentified } from '../core/darkSight';
import { splitUtterance } from '../sim/speech';
import { portraitEl } from './portrait';
import { zoomOf } from './uiZoom';

/**
 * Speech bubbles — spoken words appear OVER the speaker, comic-book style,
 * while narration stays down in the lower-third panel. Each bubble is a DOM
 * element projected from the speaker's wisp every frame (DOM beats GUI
 * textures here: crisp serif type, CSS fades, zero VRAM).
 *
 * Lifetime: a bubble STAYS until someone else speaks (or the parley ends) —
 * no read-timer racing the reader. Long lines page through the bubble in
 * readable chunks; only the last page lingers. The full text always lives in
 * the conversation log below, so nothing is ever lost.
 *
 * TTS-ready: `say()` is the single choke point every spoken line passes
 * through — a voice hook can be attached in one place when voices land.
 */

export interface BubbleRequest {
  /** One bubble per speaker: a new say() for the same id replaces the old. */
  id: string;
  /** Speaker label shown above the words. */
  name: string;
  text: string;
  /**
   * World-space point the bubble hangs over (the wisp's head), re-read every
   * frame. Return null while hidden (other floor); omit for a speaker with
   * no body in the scene — the bubble then floats above the narration panel.
   */
  anchor?: (() => Vector3 | null) | null;
  /** Whispers render hushed (italic, dimmed). */
  whisper?: boolean;
  /** Nobody asked for this word (a cut-in, a door delivery): a thin gold
   *  edge marks the bubble, matching the transcript's left rule. */
  unprompted?: boolean;
  /** Your own words style differently (ivory border, no name plate). */
  self?: boolean;
  /**
   * Hold the FINAL page too, so an awaiting caller paces on the reader.
   *
   * Off by default and deliberately: most callers `void` this, and a gate on
   * a voided promise is an affordance nobody is waiting on. The one caller
   * that wants it is the overheard-conversation chain, where each line
   * genuinely should not begin until the last was read.
   */
  gateLast?: boolean;
  /**
   * BACKGROUND TALK (a scene in the room while the lord's own parley is open).
   * It does not take the floor: the parley's bubbles are left alone, and only
   * other background bubbles yield to it. A parley speaker's say() still takes
   * the floor from everything, background included.
   */
  ambient?: boolean;
  /**
   * JOIN ON THE BUBBLE (conductor phase 3). The bubble of an overheard
   * conversation carries ONE small button to step into it - the only way in,
   * now that the Overheard panel is gone. The caller owns what pressing it does
   * (the server's join door) and decides whether the bubble gets one at all:
   * only a talk the lord could join, never his own parley's lines.
   *
   * A real <button> (focusable, Enter/Space), and the one thing in the speech
   * layer that takes the pointer: the layer is `pointer-events: none` so
   * bubbles never eat a click meant for the world, and the button alone opts
   * back in (theme.css `.speech-join`). It is disabled for the length of the
   * call, so one press is one join.
   */
  join?: { label: string; onJoin: () => void | Promise<void> };
  /**
   * Marks the bubble as a line of one overheard exchange (the server's exchange
   * key), so `stripJoins` / `retire` can reach all of that talk's bubbles at
   * once - when it ends, or the lord opens a parley of his own.
   */
  group?: string;
}

interface LiveBubble {
  el: HTMLElement;
  textEl: HTMLElement;
  /** Spoken by someone outside the lord's own parley (see BubbleRequest). */
  ambient?: boolean;
  /** The overheard exchange this line belongs to (see BubbleRequest.group). */
  group?: string;
  /** The Join button, while it is still on the bubble. */
  joinBtn?: HTMLButtonElement;
  anchor: (() => Vector3 | null) | null;
  timer: number | null;
  fading: boolean;
  /** Resolves a gate that is still waiting, so a replaced bubble never
   *  strands a window listener. There was nowhere to put this before: the
   *  reveal and read timers were local closures and `timer` belongs to the
   *  fade. */
  release: (() => void) | null;
}

/** Reveal cadence: whole page in ~1.2s, never slower than 3 chars/frame. */
const REVEAL_MS = 16;

/** A bubble page holds this many characters before paging onward. */
const PAGE_CHARS = 240;

/** Reading time for a non-final page before the next page replaces it. */
const readFor = (text: string): number => Math.min(1400 + text.length * 38, 8_000);

/** Split long speech into bubble-sized pages, preferring sentence ends. */
export function paginate(text: string, max = PAGE_CHARS): string[] {
  const t = text.trim();
  if (t.length <= max) return t ? [t] : [];
  const pages: string[] = [];
  let rest = t;
  while (rest.length > max) {
    let cut = -1;
    for (const m of rest.slice(0, max + 1).matchAll(/[.!?…]["'”’]?\s/g)) {
      cut = (m.index ?? 0) + m[0].length;
    }
    if (cut < max * 0.4) {
      const sp = rest.lastIndexOf(' ', max);
      cut = sp > max * 0.5 ? sp + 1 : max;
    }
    pages.push(rest.slice(0, cut).trim());
    rest = rest.slice(cut).trim();
  }
  if (rest) pages.push(rest);
  return pages;
}

/**
 * Clearance over the crown, matching the face pip's own lift.
 *
 * The bubble anchors to the SAME node the pip does (the crown), and carries
 * that same face inside its name plate — so while a soul speaks the bubble
 * simply takes the pip's place, at the pip's height. A pip lifts by
 * GAP_PX + size*GAP_OF_PIP, which across the pip's clamped size range is
 * about 14px; this is that number.
 */
const BUBBLE_LIFT_PX = 14;

/** Cumulative CSS zoom above an element — now one shared reading, in uiZoom,
 *  because the right-click menu turned out to need the very same arithmetic
 *  and a third copy was one copy too many. */
const bubbleZoom = zoomOf;

export class SpeechBubbles {
  private readonly layer: HTMLElement;
  private readonly live = new Map<string, LiveBubble>();
  private scene: Scene | null = null;
  private observer: Observer<Scene> | null = null;
  /** Backend origin for portraits; unset = name plate only, as before. */
  private portraitBase = '';
  /** Future TTS: called with every spoken line as it starts revealing. */
  onSpeak: ((speakerId: string, name: string, text: string) => void) | null = null;

  constructor(parent: HTMLElement) {
    this.layer = document.createElement('div');
    this.layer.className = 'speech-layer';
    parent.appendChild(this.layer);
  }

  /** Where portraits live. Called once when the backend origin is known. */
  setPortraitBase(base: string): void {
    this.portraitBase = base;
  }

  /**
   * The name plate — a face beside the name when this soul has been painted.
   *
   * Who is talking is the single thing a bubble must never leave in doubt,
   * and in a room of ten a name alone makes the reader do the work. The
   * circle is the SAME one the HUD and the parley rail use, so a face learned
   * anywhere is recognised everywhere. It appears only if a portrait truly
   * loads: initials-discs over every head would be clutter, not help.
   */
  private buildPlate(id: string, name: string): HTMLElement {
    const plate = document.createElement('div');
    plate.className = 'speech-name';
    const real = id && id !== 'player' && !id.startsWith('name:');
    // SIGHT hides the face; IDENTITY hides the name (doors WP4): a voice he
    // knows in the dark is named under a "?" face.
    const shape = real && isSilhouette(id);
    const unknown = real && isUnidentified(id);
    if (shape) {
      // A SHAPE IN THE DARK (the room lighting epic): a voice from a body the
      // player cannot make out wears a "?" on shadow — no portrait is even
      // asked for, and none of the per-soul colour that would say who.
      const pip = portraitEl(id, '?', false, { noImage: true });
      pip.classList.add('speech-face');
      pip.style.background = 'radial-gradient(circle at 50% 40%, #1a1d26, #07080c)';
      pip.style.color = 'rgba(170, 186, 214, 0.8)';
      plate.classList.add('speech-name-faced');
      plate.appendChild(pip);
    } else if (real && this.portraitBase) {
      const pip = portraitEl(id, name, false, {
        base: this.portraitBase,
        onlyWithFace: true,
        onFace: () => plate.classList.add('speech-name-faced'),
      });
      pip.classList.add('speech-face');
      plate.appendChild(pip);
    }
    const label = document.createElement('span');
    label.className = 'speech-name-text';
    // ...and no name under the "?" either, whatever name the caller had
    // (an entry line, an ambient word): the shape's label, as the rail's.
    label.textContent = unknown ? DARK_FIGURE_LABEL : name;
    plate.appendChild(label);
    return plate;
  }

  /** Follow this scene's camera (called by each tier on build). */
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
   * Show a line of speech over its speaker; everyone else's bubble fades
   * (a bubble lives until the NEXT person talks). Long lines page through;
   * resolves once the final page is fully revealed.
   */
  async say(req: BubbleRequest): Promise<void> {
    // A BUBBLE IS WHAT WAS SPOKEN ALOUD. Nothing else.
    //
    // Most callers hand over a line the server already split, so this is a
    // no-op for them — but not all lines come that way. The council's opening
    // is built mechanically as one string with its stage direction inside it
    // ("*Richard Sawyer calls the council to order.* My lord, the council is
    // seated…"), and cleanSpeech does not touch asterisks: it strips brackets,
    // Thought:/Speech: leakage and raw JSON, and splitting the narration out
    // is splitUtterance's job, which nothing on this path was calling. So the
    // chancellor's bubble read his own stage direction out loud.
    //
    // Fixed HERE because say() is, by its own docstring, "the single choke
    // point every spoken line passes through" — and when voices land it is
    // also the thing that will be READ ALOUD, where a narrator's line in a
    // character's mouth would be far worse than it looks now.
    //
    // Falls back to the original when a line is ALL narration: the overheard
    // ear voices "*They lean close, voices too low to catch.*" as a bubble on
    // purpose, and an empty bubble is not an improvement.
    const spoken = splitUtterance(req.text)
      .filter((s) => s.kind === 'speech')
      .map((s) => s.text)
      .join(' ')
      .trim();
    if (spoken) req = { ...req, text: spoken };

    // The floor changes speaker: previous bubbles yield. A BACKGROUND word
    // (req.ambient) yields only to other background words - it never knocks
    // the parley's own speaker off the stage.
    for (const [id, b] of [...this.live]) {
      if (id === req.id) this.dismiss(id);
      else if (req.ambient && !b.ambient) continue;
      else this.fadeOut(id, b);
    }

    const el = document.createElement('div');
    el.className =
      'speech-bubble' +
      (req.whisper ? ' speech-whisper' : '') +
      (req.self ? ' speech-self' : '') +
      (req.unprompted ? ' speech-unprompted' : '') +
      (req.anchor ? '' : ' speech-floating');
    if (!req.self) el.appendChild(this.buildPlate(req.id, req.name));
    const textEl = document.createElement('div');
    textEl.className = 'speech-text';
    el.appendChild(textEl);
    const joinBtn = req.join ? this.buildJoin(req.join) : undefined;
    if (joinBtn) el.appendChild(joinBtn);
    this.layer.appendChild(el);

    const bubble: LiveBubble = {
      el, textEl, anchor: req.anchor ?? null, timer: null, fading: false, release: null,
      ambient: !!req.ambient, group: req.group, joinBtn,
    };
    this.live.set(req.id, bubble);
    this.reproject();
    this.onSpeak?.(req.id, req.name, req.text);

    const pages = paginate(req.text);
    for (let i = 0; i < pages.length; i++) {
      const last = i === pages.length - 1;
      const shown = last ? pages[i] : pages[i] + ' …';
      const done = await this.reveal(req.id, bubble, shown);
      if (!done) return; // replaced mid-line — the new speaker owns the stage
      if (!last || req.gateLast) {
        await this.gate(bubble, readFor(pages[i]));
        if (this.live.get(req.id) !== bubble) return;
      }
    }
    // The final page stays put until someone else speaks or the scene ends.
  }

  /**
   * Hold the page until the reader says go — or, with the toggle off, until
   * the read timer fires exactly as before.
   *
   * This is the fix for "it blasts through them too fast", and it is
   * CONSISTENT with the module's stated design rather than a reversal of it:
   * the header already says a bubble stays until someone else speaks, "no
   * read-timer racing the reader". Paging was the one place a timer still
   * raced them.
   *
   * The listener is on `window` at CAPTURE, not on the bubble: the speech
   * layer is `pointer-events: none` by design (theme.css) so the bubbles
   * never eat clicks meant for the world, and "click anywhere to continue"
   * is the genre convention anyway.
   *
   * There is still a timer in gated mode — two minutes of it. A gate with no
   * ceiling is a way for one dropped pointer event to hang a conversation
   * forever with no way out but reloading.
   */
  private gate(bubble: LiveBubble, ms: number): Promise<void> {
    return new Promise((resolve) => {
      const gated = settings.current.clickToContinue;
      let done = false;
      const finish = (): void => {
        if (done) return;
        done = true;
        window.clearTimeout(timer);
        window.removeEventListener('pointerdown', onPointer, true);
        window.removeEventListener('keydown', onKey, true);
        bubble.el.classList.remove('speech-more');
        if (bubble.release === finish) bubble.release = null;
        resolve();
      };
      const onPointer = (): void => {
        if (document.body.classList.contains('map-overlay-open')) return;
        finish();
      };
      const onKey = (e: KeyboardEvent): void => {
        if (document.body.classList.contains('map-overlay-open')) return;
        // Not while they are typing their own reply: the dialogue input has
        // focus for most of a parley, and Space is a character there.
        const t = e.target as HTMLElement | null;
        if (t && (/^(INPUT|TEXTAREA)$/.test(t.tagName) || t.isContentEditable)) return;
        if (e.key === ' ' || e.key === 'Enter') finish();
      };
      const timer = window.setTimeout(finish, gated ? 120_000 : ms);
      if (gated) {
        bubble.el.classList.add('speech-more');
        window.addEventListener('pointerdown', onPointer, true);
        window.addEventListener('keydown', onKey, true);
      }
      // So a bubble replaced mid-gate never strands the listeners.
      bubble.release = finish;
    });
  }

  /**
   * Streaming variant of say(): opens the speaker's bubble at once and reveals text
   * as feed() appends it (the typewriter cursor chases the growing target), for SSE
   * dialogue. Returns a handle — call feed(delta) per chunk, end(finalText?) when the
   * turn completes. No pagination (spoken-only lines are short); the bubble grows.
   */
  beginSay(req: BubbleRequest): {
    feed: (delta: string) => void;
    end: (finalText?: string) => void;
    adopt: (id: string, name: string, anchor?: (() => Vector3 | null) | null) => void;
  } {
    for (const [id, b] of [...this.live]) {
      if (id === req.id) this.dismiss(id);
      else this.fadeOut(id, b);
    }
    // WHO IS SPEAKING IS NOT KNOWN WHEN THE STREAM OPENS.
    //
    // The first delta arrives long before the turn payload that names the bid
    // winner, so a streaming caller can only open the bubble on its best guess
    // — the NPC the parley was opened with. In a two-hander that guess is
    // always right; at a council of ten it is right once. `adopt()` is how the
    // caller corrects it the moment `winner_id` lands: the bubble re-keys, the
    // name plate is rewritten and the anchor moves to the real speaker's head,
    // all without disturbing the text already revealed.
    let curId = req.id;
    let curName = req.name;
    const el = document.createElement('div');
    el.className =
      'speech-bubble' +
      (req.whisper ? ' speech-whisper' : '') +
      (req.self ? ' speech-self' : '') +
      (req.anchor ? '' : ' speech-floating');
    let nameEl: HTMLElement | null = null;
    if (!req.self) {
      nameEl = this.buildPlate(req.id, req.name);
      el.appendChild(nameEl);
    }
    const textEl = document.createElement('div');
    textEl.className = 'speech-text';
    el.appendChild(textEl);
    this.layer.appendChild(el);

    const bubble: LiveBubble = { el, textEl, anchor: req.anchor ?? null, timer: null, fading: false, release: null };
    this.live.set(curId, bubble);
    this.reproject();

    let target = '';
    let shown = 0;
    let ended = false;
    const timer = window.setInterval(() => {
      if (this.live.get(curId) !== bubble) {
        window.clearInterval(timer);
        return; // replaced by a new speaker
      }
      if (shown < target.length) {
        const step = Math.max(2, Math.round((target.length - shown) / 22));
        shown = Math.min(target.length, shown + step);
        bubble.textEl.textContent = target.slice(0, shown);
      } else if (ended) {
        window.clearInterval(timer);
      }
    }, REVEAL_MS);

    return {
      feed: (delta: string): void => {
        target += delta;
      },
      /** Re-home a streaming bubble onto the speaker it turned out to be. */
      adopt: (id: string, name: string, anchor?: (() => Vector3 | null) | null): void => {
        if (this.live.get(curId) !== bubble) return; // already replaced
        if (id !== curId) {
          // Someone else's live bubble under the true id would be orphaned by
          // the re-key, so it yields exactly as it would to any new speaker.
          const clash = this.live.get(id);
          if (clash && clash !== bubble) this.fadeOut(id, clash);
          this.live.delete(curId);
          this.live.set(id, bubble);
          curId = id;
        }
        curName = name;
        if (nameEl) {
          // The whole plate is rebuilt, not just its text: adopting a new
          // speaker changes the FACE as well as the name, and writing over
          // textContent would delete the portrait and leave the wrong one's
          // circle in place — which is the very bug this method exists for.
          const fresh = this.buildPlate(id, name);
          nameEl.replaceWith(fresh);
          nameEl = fresh;
        }
        if (anchor !== undefined) {
          bubble.anchor = anchor ?? null;
          el.classList.toggle('speech-floating', !anchor);
        }
        this.reproject();
      },
      end: (finalText?: string): void => {
        if (typeof finalText === 'string') target = finalText;
        ended = true;
        if (this.live.get(curId) === bubble) {
          this.onSpeak?.(curId, curName, target);
          if (shown >= target.length) bubble.textEl.textContent = target;
        }
      },
    };
  }

  /** Remove a speaker's bubble immediately (their next line replaces it). */
  dismiss(id: string): void {
    const b = this.live.get(id);
    if (!b) return;
    if (b.timer !== null) window.clearTimeout(b.timer);
    b.release?.();
    b.el.remove();
    this.live.delete(id);
  }

  clear(): void {
    for (const id of [...this.live.keys()]) this.dismiss(id);
  }

  /** The Join button: a real, focusable <button> that is the only thing in
   *  the speech layer taking the pointer. Disabled while its call runs. */
  private buildJoin(join: {
    label: string;
    onJoin: () => void | Promise<void>;
  }): HTMLButtonElement {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'speech-join';
    btn.textContent = join.label;
    // A press on the bubble is for the bubble, never a pick in the world.
    btn.addEventListener('pointerdown', (e) => e.stopPropagation());
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (btn.disabled) return;
      btn.disabled = true;
      void Promise.resolve(join.onJoin())
        .catch(() => undefined)
        .finally(() => {
          if (btn.isConnected) btn.disabled = false;
        });
    });
    return btn;
  }

  /** Take the Join button off every live bubble (those of one overheard
   *  exchange, or all). The bubbles themselves stay. */
  stripJoins(group?: string): void {
    for (const b of this.live.values()) {
      if (group !== undefined && b.group !== group) continue;
      b.joinBtn?.remove();
      b.joinBtn = undefined;
    }
  }

  /**
   * An overheard exchange is over (or no longer joinable, or the lord has
   * stepped in): its Join buttons go NOW, and its bubbles fade after `holdMs`,
   * so a last line is not whisked away before it is read. With no group, every
   * overheard bubble.
   */
  retire(group?: string, holdMs = 0): void {
    this.stripJoins(group);
    const fade = (): void => {
      for (const [id, b] of [...this.live]) {
        if (b.group === undefined) continue;
        if (group !== undefined && b.group !== group) continue;
        this.fadeOut(id, b);
      }
    };
    if (holdMs > 0) window.setTimeout(fade, holdMs);
    else fade();
  }

  /** Typewriter one page into the bubble; false if the bubble was replaced. */
  private reveal(id: string, bubble: LiveBubble, text: string): Promise<boolean> {
    return new Promise((resolve) => {
      let i = 0;
      const step = Math.max(3, Math.round(text.length / 75));
      const timer = window.setInterval(() => {
        if (this.live.get(id) !== bubble) {
          window.clearInterval(timer);
          resolve(false);
          return;
        }
        i = Math.min(text.length, i + step);
        bubble.textEl.textContent = text.slice(0, i);
        if (i >= text.length) {
          window.clearInterval(timer);
          resolve(true);
        }
      }, REVEAL_MS);
    });
  }

  private fadeOut(id: string, bubble: LiveBubble): void {
    if (this.live.get(id) !== bubble || bubble.fading) return;
    bubble.release?.();
    bubble.fading = true;
    bubble.el.classList.add('speech-fade');
    bubble.timer = window.setTimeout(() => {
      if (this.live.get(id) === bubble) {
        bubble.el.remove();
        this.live.delete(id);
      }
    }, 650);
  }

  /** Pin every anchored bubble over its speaker's head (CSS pixels). */
  private reproject(): void {
    if (this.live.size === 0) return;
    const scene = this.scene;
    const camera = scene?.activeCamera;
    if (!scene || !camera) return;
    const engine = scene.getEngine();
    const rw = engine.getRenderWidth();
    const rh = engine.getRenderHeight();
    const canvas = engine.getRenderingCanvas();
    const scaleX = canvas ? canvas.clientWidth / rw : 1;
    const scaleY = canvas ? canvas.clientHeight / rh : 1;
    // The camera's OWN matrices, projection forcibly rebuilt for the current
    // size — scene.getTransformMatrix() is whatever was set last, and a stale
    // one scales about the screen centre, which slides a bubble off its
    // speaker and swaps the side it sits on as the camera turns. Same fix,
    // same reason, as AvatarPips.reproject(); the two must agree or a face and
    // its words part company.
    const xf = camera.getViewMatrix().multiply(camera.getProjectionMatrix(true));
    const vp = camera.viewport.toGlobal(rw, rh);

    for (const b of this.live.values()) {
      if (!b.anchor) continue; // floating bubble: CSS-positioned
      const world = b.anchor();
      if (!world) {
        b.el.style.visibility = 'hidden';
        continue;
      }
      const p = Vector3.Project(world, Matrix.IdentityReadOnly, xf, vp);
      if (p.z < 0 || p.z > 1) {
        b.el.style.visibility = 'hidden';
        continue;
      }
      // LOCKED to the speaker: no viewport clamping — a bubble that slides
      // along the screen edge reads as belonging to nobody. If the camera
      // pans the speaker out of view, the bubble goes with them.
      const w = canvas?.clientWidth ?? rw;
      const h = canvas?.clientHeight ?? rh;
      const x = p.x * scaleX;
      const y = p.y * scaleY;
      if (x < -160 || x > w + 160 || y < -40 || y > h + 200) {
        b.el.style.visibility = 'hidden';
        continue;
      }
      b.el.style.visibility = '';
      // DIVIDED BY THE BOX'S ZOOM. Settings' uiScale is `#ui { zoom }`, and CSS
      // zoom multiplies the coordinate space of everything inside it — so a
      // bubble projected to a screen point and written as that many pixels
      // landed uiScale times further out, drifting off its speaker exactly as
      // the face pips did. Babylon's own in-canvas labels never moved, which
      // is what made the two look like different bugs.
      const z = bubbleZoom(this.layer);
      b.el.style.transform = `translate(-50%, -100%) translate(${(x / z).toFixed(1)}px, `
        + `${((y - BUBBLE_LIFT_PX * z) / z).toFixed(1)}px)`;
    }
  }
}
