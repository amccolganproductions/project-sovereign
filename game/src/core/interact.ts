import { PointerEventTypes } from '@babylonjs/core';
import type { AbstractMesh, PickingInfo, Scene } from '@babylonjs/core';
import { getPixelPicker } from './pixelPick';

/** How close (world units) you must be before a parley can open. */
export const PARLEY_RANGE = 30;

export interface PickedNpc {
  id: string;
  name: string;
  activity?: string;
  /** True when a persistent nameplate already floats over this wisp — the
   * hover label must stay silent then, or the name doubles up on screen. */
  labeled?: boolean;
}

/** Wisp metadata reader shared by every tier (interior + street life). */
export function pickedNpc(picked: AbstractMesh | null): PickedNpc | null {
  const md = picked?.metadata as { liveNpc?: PickedNpc; lifeNpc?: PickedNpc } | null | undefined;
  return md?.liveNpc ?? md?.lifeNpc ?? null;
}

/**
 * A drag-free LEFT click — a tap, not a camera pan.
 *
 * Left-drag pans the camera and a left tap has always done nothing, which is
 * why "click to stop walking" had nowhere to attach: the only pointer handler
 * in the interior was the right-click menu, so a walk could only be
 * interrupted by taking a menu action. A tap is the gesture a player reaches
 * for to say "stop", so it needs a real listener.
 */
export function onLeftTap(
  scene: Scene,
  handler: (ev: PointerEvent, pick: PickingInfo | null) => void,
): void {
  let downX = 0;
  let downY = 0;
  scene.onPointerObservable.add((info) => {
    const ev = info.event as PointerEvent;
    if (info.type === PointerEventTypes.POINTERDOWN && ev.button === 0) {
      downX = ev.clientX;
      downY = ev.clientY;
      return;
    }
    if (info.type !== PointerEventTypes.POINTERUP || ev.button !== 0) return;
    if (Math.hypot(ev.clientX - downX, ev.clientY - downY) > 6) return; // a pan
    handler(ev, scene.pick(scene.pointerX, scene.pointerY));
  });
}

/**
 * A drag-free MIDDLE click — the gesture wheel's gesture.
 *
 * Middle-DRAG pans the camera (CameraRig treats every non-right drag as a
 * pan), so the same 6px threshold separates a tap from a pan without
 * touching the rig. The browser's own middle-button behaviours — Chrome's
 * autoscroll fires on mousedown, Firefox pastes on auxclick — must be
 * suppressed for button 1 only, at the canvas, or the wheel opens under a
 * scrolling compass rose.
 */
export function onMiddleClick(
  scene: Scene,
  handler: (ev: PointerEvent, pick: PickingInfo | null) => void,
): void {
  const canvas = scene.getEngine().getRenderingCanvas();
  if (canvas) {
    const noAutoscroll = (ev: MouseEvent): void => {
      if (ev.button === 1) ev.preventDefault(); // Chrome autoscroll
    };
    const noPaste = (ev: MouseEvent): void => {
      if (ev.button === 1) ev.preventDefault(); // Firefox paste et al.
    };
    canvas.addEventListener('mousedown', noAutoscroll);
    canvas.addEventListener('auxclick', noPaste);
    // The canvas outlives every scene: its listeners go with the scene that set them
    // (w2+3 review neon-C17 - every tier mounts this now, two more each switch).
    scene.onDisposeObservable.add(() => {
      canvas.removeEventListener('mousedown', noAutoscroll);
      canvas.removeEventListener('auxclick', noPaste);
    });
  }
  let downX = 0;
  let downY = 0;
  scene.onPointerObservable.add((info) => {
    const ev = info.event as PointerEvent;
    if (info.type === PointerEventTypes.POINTERDOWN && ev.button === 1) {
      downX = ev.clientX;
      downY = ev.clientY;
      return;
    }
    if (info.type !== PointerEventTypes.POINTERUP || ev.button !== 1) return;
    if (Math.hypot(ev.clientX - downX, ev.clientY - downY) > 6) return; // a pan
    const picker = getPixelPicker(scene);
    // (a pick that lands after its scene is gone opens nothing over the next)
    if (picker) void picker.pick(scene.pointerX, scene.pointerY).then((pick) => { if (!scene.isDisposed) handler(ev, pick); });
    else handler(ev, scene.pick(scene.pointerX, scene.pointerY));
  });
}

/**
 * A drag-free right click. Right-drag rotates the camera, so a menu must
 * only open when the button went down and came up in (almost) the same spot.
 */
export function onRightClick(
  scene: Scene,
  handler: (ev: PointerEvent, pick: PickingInfo | null) => void,
): void {
  let downX = 0;
  let downY = 0;
  scene.onPointerObservable.add((info) => {
    const ev = info.event as PointerEvent;
    if (info.type === PointerEventTypes.POINTERDOWN && ev.button === 2) {
      downX = ev.clientX;
      downY = ev.clientY;
      return;
    }
    if (info.type !== PointerEventTypes.POINTERUP || ev.button !== 2) return;
    if (Math.hypot(ev.clientX - downX, ev.clientY - downY) > 6) return; // camera drag
    const picker = getPixelPicker(scene);
    // (a pick that lands after its scene is gone opens nothing over the next)
    if (picker) void picker.pick(scene.pointerX, scene.pointerY).then((pick) => { if (!scene.isDisposed) handler(ev, pick); });
    else handler(ev, scene.pick(scene.pointerX, scene.pointerY));
  });
}
