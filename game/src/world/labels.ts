import { MeshBuilder, Scene, Vector3 } from '@babylonjs/core';
import { AdvancedDynamicTexture, Ellipse, Rectangle, TextBlock } from '@babylonjs/gui';
import { effectiveUiScale } from '../core/settings';

/**
 * WORLD LABELS AND THE UI SCALE.
 *
 * These are Babylon GUI TextBlocks drawn INSIDE the canvas, and no CSS can
 * reach inside a canvas -- `#ui { zoom }` has never touched them. So at 200%
 * every panel doubled and the room names stayed exactly as small as they were,
 * which is what "the hover text is still tiny" turned out to mean.
 *
 * Each block remembers the size it was ASKED for, so re-applying a new scale
 * always multiplies the original rather than compounding the last one.
 */
interface BaseSize { font: number; outline: number; offsetY?: number }
const scaledLabels = new Map<TextBlock, BaseSize>();

function applyScale(text: TextBlock, base: BaseSize, scale: number): void {
  text.fontSize = Math.round(base.font * scale);
  // The outline is a stroke in the same pixel space; leaving it at 4 while the
  // glyphs double turns a crisp shadow into a hairline.
  text.outlineWidth = base.outline * scale;
  // The lift off the anchor is in the same pixel space too: doubled glyphs on
  // an unscaled lift collide (bug inbox 10-21 scaling sweep).
  if (base.offsetY !== undefined) text.linkOffsetY = Math.round(base.offsetY * scale);
}

/** A label lift written by a caller after creation, in the label's scaled px.
 *  (Read at the write: a later change of the UI scale re-sizes the glyphs but
 *  not this lift until the caller writes it again.) */
export function scaledLift(px: number): number {
  return Math.round(px * effectiveUiScale());
}

/** Re-size every live world label. Called when the player changes the scale. */
export function rescaleWorldLabels(): void {
  const scale = effectiveUiScale();
  for (const [text, base] of scaledLabels) applyScale(text, base, scale);
}

if (typeof window !== 'undefined') {
  window.addEventListener('sovereign:settings', rescaleWorldLabels);
  // The applied scale is capped by the window, so a resize can change it even
  // when the setting has not moved.
  window.addEventListener('resize', rescaleWorldLabels);
}

export interface LabelStyle {
  fontSize: number;
  color: string;
  alpha: number;
}

export const LABEL_STYLES = {
  kingdom: { fontSize: 30, color: '#E8C95C', alpha: 0.95 },
  duchy: { fontSize: 13, color: '#F6F0DE', alpha: 0.7 },
  place: { fontSize: 14, color: '#F6F0DE', alpha: 0.85 },
  minor: { fontSize: 11, color: '#F6F0DE', alpha: 0.6 },
} satisfies Record<string, LabelStyle>;

export interface WorldLabelStyle {
  fontSize: number;
  color: string;
  alpha?: number;
  fontWeight?: string;
  /** Defaults to the standard 4px dark-parchment outline. */
  outlineWidth?: number;
  outlineColor?: string;
  linkOffsetY?: number;
}

/**
 * The world-label LOOK, once: Cinzel smallcaps over the dark outline.
 * Every floating name in the game routes through here; callers own the
 * linking (mesh vs live anchor), visibility and disposal.
 */
export function makeWorldLabel(
  gui: AdvancedDynamicTexture,
  id: string,
  textValue: string,
  style: WorldLabelStyle,
): TextBlock {
  const text = new TextBlock(id, textValue.toUpperCase());
  text.fontFamily = 'Cinzel, serif';
  text.color = style.color;
  if (style.alpha !== undefined) text.alpha = style.alpha;
  if (style.fontWeight) text.fontWeight = style.fontWeight;
  text.outlineColor = style.outlineColor ?? 'rgba(20, 15, 8, 0.85)';
  const base: BaseSize = { font: style.fontSize, outline: style.outlineWidth ?? 4,
    offsetY: style.linkOffsetY };
  scaledLabels.set(text, base);
  applyScale(text, base, effectiveUiScale());
  // Callers own disposal; drop the entry with the block so the map cannot
  // outlive a tier and quietly hold every label the session ever drew.
  text.onDisposeObservable.add(() => scaledLabels.delete(text));

  gui.addControl(text);
  return text;
}

/**
 * Floating world label: a Cinzel TextBlock linked to an invisible anchor
 * mesh at a world position. One AdvancedDynamicTexture per scene.
 */
export function attachLabel(
  gui: AdvancedDynamicTexture,
  scene: Scene,
  id: string,
  textValue: string,
  position: Vector3,
  style: LabelStyle,
): TextBlock {
  const anchor = MeshBuilder.CreateBox(`anchor:${id}`, { size: 0.1 }, scene);
  anchor.position.copyFrom(position);
  anchor.isVisible = false;
  const text = makeWorldLabel(gui, `label:${id}`, textValue, style);
  text.linkWithMesh(anchor);
  return text;
}

/** A murmur badge over a doorway, and the one call that takes it all down. */
export interface MurmurBadge {
  control: Rectangle;
  dispose(): void;
}

/**
 * VOICES BEYOND THE DOOR (bug inbox 10-21: "it's this tiny ... in the door —
 * any chance of something a bit more noticeable?"). It was a lone 11 px '…'
 * at 60% alpha, which on a 5120-wide screen was a speck in the doorway.
 *
 * Now a dark pill with a gold rim, its three dots lighting in turn the way a
 * talker's do — you know a conversation is going on in there, never the
 * words (the cue's own contract; whispers raise no badge at all). It reads
 * the UI scale like every world label; the room read that draws it re-draws
 * it every few seconds, so a changed setting reaches it on the next one.
 *
 * The dots STEP three times a second rather than easing every frame: the
 * labels texture is full-screen, and a control changed each frame would
 * repaint all of it every frame for the sake of three dots.
 */
export function attachMurmurBadge(
  gui: AdvancedDynamicTexture,
  scene: Scene,
  id: string,
  position: Vector3,
): MurmurBadge {
  const anchor = MeshBuilder.CreateBox(`anchor:${id}`, { size: 0.1 }, scene);
  anchor.position.copyFrom(position);
  anchor.isVisible = false;
  anchor.isPickable = false;
  const s = effectiveUiScale();
  // Signed: the dots' offsets run negative (a floor of 1 px here once stacked
  // the left dot under the middle one and dropped the lit dot instead of
  // lifting it).
  const px = (n: number): string => `${Math.round(n * s)}px`;
  const pill = new Rectangle(`murmur:${id}`);
  pill.width = px(72);
  pill.height = px(36);
  pill.cornerRadius = Math.round(18 * s);
  pill.thickness = Math.max(1, 1.5 * s);
  pill.color = '#C9A44C';
  pill.background = 'rgba(20, 15, 8, 0.82)';
  pill.isHitTestVisible = false;   // the floor disc is what answers a click
  gui.addControl(pill);
  pill.linkWithMesh(anchor);
  const dots: Ellipse[] = [];
  for (let i = 0; i < 3; i++) {
    const d = new Ellipse(`murmur:${id}:${i}`);
    d.width = px(10);
    d.height = px(10);
    d.thickness = 0;
    d.background = '#F6F0DE';
    d.left = px((i - 1) * 18);
    d.alpha = 0.35;
    d.isHitTestVisible = false;
    pill.addControl(d);
    dots.push(d);
  }
  // One dot lit at a time, then a beat with none: 0, 1, 2, rest.
  let step = -1;
  const obs = scene.onBeforeRenderObservable.add(() => {
    const now = Math.floor(performance.now() / 330) % 4;
    if (now === step) return;
    step = now;
    for (let i = 0; i < 3; i++) {
      const lit = i === step;
      dots[i].alpha = lit ? 1 : 0.35;
      dots[i].top = lit ? px(-3) : '0px';
    }
  });
  return {
    control: pill,
    dispose(): void {
      scene.onBeforeRenderObservable.remove(obs);
      pill.dispose();
      anchor.dispose();
    },
  };
}
