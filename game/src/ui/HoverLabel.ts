import { PointerEventTypes } from '@babylonjs/core';
import type {
  AbstractMesh,
  Nullable,
  Observer,
  PointerInfo,
  Scene,
  TransformNode,
} from '@babylonjs/core';
import type { TextBlock } from '@babylonjs/gui';
import type { AdvancedDynamicTexture } from '@babylonjs/gui';
import { pickedNpc } from '../core/interact';
import { getPixelPicker, isPickOccluder } from '../core/pixelPick';
import { makeWorldLabel, scaledLift } from '../world/labels';
import { posternSeen } from '../render/timberWorks';

/**
 * A floating name that follows the wisp under the cursor. It shows exactly
 * what the right-click menu already reveals — names are masked to a role
 * ("A servant") for the unmet at the /api/room boundary, so the metadata is
 * already the safe string and this can never leak an identity you haven't
 * earned. Ray-tests only wisp pick spheres, throttled, and yields mid-drag,
 * so it costs nothing while you pan.
 */
/** How far over the anchor the name floats when nothing else is up there. */
const NAME_LIFT = 28;

export class HoverLabel {
  private readonly scene: Scene;
  private readonly label: TextBlock;
  private readonly observer: Nullable<Observer<PointerInfo>>;
  private readonly onShow?: () => void;
  /** How much room the face-pip is taking over this soul, in GUI pixels. */
  private readonly liftOf?: (cid: string) => number;
  private linked: AbstractMesh | TransformNode | null = null;
  private lastAt = 0;
  /** Optional fallback picker (e.g. market stalls) called when no mesh-metadata target is under cursor. */
  private extraPicker: ((blocked: boolean) => { node: TransformNode; text: string } | null) | null = null;
  /** Which hover request is the live one. A GPU readback resolves a frame or
   *  two later, so a stale answer must never clear what a newer one just set. */
  private hoverSeq = 0;

  constructor(
    scene: Scene,
    gui: AdvancedDynamicTexture,
    onShow?: () => void,
    liftOf?: (cid: string) => number,
  ) {
    this.scene = scene;
    this.onShow = onShow;
    this.liftOf = liftOf;

    const t = makeWorldLabel(gui, 'hover-name', '', {
      fontSize: 15, color: '#E8E0CC',
      outlineWidth: 3, outlineColor: '#000000', linkOffsetY: -28,
    });
    t.isHitTestVisible = false;
    t.isVisible = false;
    this.label = t;

    this.observer = scene.onPointerObservable.add((info) => {
      if (info.type !== PointerEventTypes.POINTERMOVE) return;
      if ((info.event as PointerEvent).buttons !== 0) return; // mid-drag: leave it
      const now = performance.now();
      if (now - this.lastAt < 60) return; // throttle the pick
      this.lastAt = now;
      // Pick ONLY meshes carrying interactable metadata — never a bare
      // scene.pick over all geometry on every mouse move. Stations, doors
      // and wardrobes joined the set with the act lane (The Stage): the
      // hover IS how a player learns what can be acted on, before ever
      // right-clicking.
      const cpuPick = (): AbstractMesh | null => {
        const hit = scene.pick(scene.pointerX, scene.pointerY, (m) => {
        // A custom predicate REPLACES Babylon's own enabled/pickable test
        // (ray.core.js: `if (predicate) ... else if (!isEnabled ...)`), so
        // without this line every floor's disabled souls and stations answer
        // the hover at once, and a hand over the hall names a body a ceiling up.
        if (!m.isEnabled(true)) return false;
        // A WALL IS IN THE SET AS AN OCCLUDER, NEVER AS A TARGET. Because the
        // predicate only ever accepted interactables, the closest ACCEPTED
        // hit behind a solid wall won: hovering masonry named the chair in
        // the next room, and right-click opened its menu (playtest
        // 2026-09-20). Walls stay `isPickable = false` — the walk lane and
        // every bare `scene.pick` must go on ignoring them — so the name test
        // comes BEFORE the pickable one, and a wall that wins the ray is
        // turned into a miss below (the label hides). The level gate is the
        // `isEnabled` line above: only the storey on show is enabled.
        if (isPickOccluder(scene, m)) return true; // a wall, or a shown keep shell
        if (!m.isPickable) return false;
        const md = m.metadata as {
          liveNpc?: unknown;
          lifeNpc?: unknown;
          stairs?: unknown;
          station?: unknown;
          door?: unknown;
          wardrobe?: unknown;
          postern?: unknown;
          body?: unknown;
          marketCross?: unknown;
          townWell?: unknown;
        } | null;
        // (w2+3 review Carbon C23) a body on the ground too: its label is "The body of ..." (apply,
        // below), and a tier with no pixel picker (the street) asks only this ray
        return !!(
          md?.body ||
          md?.liveNpc ||
          md?.lifeNpc ||
          md?.stairs ||
          md?.station ||
          md?.door ||
          md?.wardrobe ||
          md?.postern ||
          md?.marketCross ||
          md?.townWell
        );
      });
        const picked = hit?.hit ? hit.pickedMesh : null;
        // The wall won the ray: whatever stands behind it is not on show.
        if (picked && isPickOccluder(scene, picked)) return null;
        return picked;
      };
      // Pixel-exact where the tier offers one: a soul's name follows what the
      // pixel under the cursor is SHOWING, posed body and all. Furniture is
      // not in the GPU pass, so a miss there still asks the ray.
      const picker = getPixelPicker(scene);
      if (!picker) {
        this.apply(cpuPick());
        return;
      }
      const seq = ++this.hoverSeq;
      void picker.pickHover(scene.pointerX, scene.pointerY).then((mesh) => {
        if (seq !== this.hoverSeq) return; // superseded, not a miss
        this.apply(mesh ?? cpuPick());
      });
    });

    scene.onDisposeObservable.add(() => this.dispose());
  }

  /** Register an optional fallback hover target (e.g. thin-instanced market stalls). */
  setExtraPicker(fn: ((blocked: boolean) => { node: TransformNode; text: string } | null) | null): void {
    this.extraPicker = fn;
  }

  private apply(mesh: AbstractMesh | null): void {
    const npc = mesh ? pickedNpc(mesh) : null;
    const md = mesh?.metadata as {
      stairs?: unknown;
      station?: { name?: string; kind?: string };
      /** A caption that outranks the station's own name. A babe in arms
       *  has no wisp and therefore no head to hang a nameplate off; the
       *  cradle she is laid in wears her name instead. */
      hoverName?: string;
      door?: { toName?: string };
      wardrobe?: unknown;
      /** A body lying in the room (Epic B). */
      body?: { cid: string; name: string };
      /** (PLAN_SALLY) a postern's box: its way out named in a siege (`out_to`), else barred. */
      postern?: { out_to?: string | null };
      marketCross?: unknown;
      townWell?: unknown;
    } | null;
    // A persistent nameplate already floats over anyone the player has
    // met — hovering them again would just stack a second copy of the
    // same name a dozen pixels away.
    // A SOUL'S NAME HANGS OFF THE CROWN, NOT THE PICK BOX.
    //
    // The pick sphere sits at a fixed 1.2m collar, so a name pinned to it
    // rode the WAIST once the camera came close — the same mistake in metres
    // the face-pip used to make. `crown` is the live head accessor every
    // wisp now hands out with its metadata. And where a painted face is
    // already floating there, the name steps up over it rather than through
    // it: the pip owns that space and reports how much of it it is using.
    const crown = (mesh?.metadata as { crown?: () => TransformNode } | null)?.crown?.();
    let handled = true;
    if (mesh && npc && !npc.labeled) {
      this.show(crown ?? mesh, npc.name, this.liftOf?.(npc.id) ?? 0);
    } else if (mesh && !npc && md?.stairs) this.show(mesh, 'Stairs');
    else if (mesh && !npc && md?.station)
      this.show(mesh, md.hoverName || md.station.name || 'A place to stand');
    else if (mesh && !npc && md?.door)
      this.show(mesh, md.door.toName ? `Door — ${md.door.toName}` : 'A door');
    else if (mesh && !npc && md?.wardrobe) this.show(mesh, 'Wardrobe');
    else if (mesh && !npc && md?.body) this.show(mesh, `The body of ${md.body.name}`);
    else if (mesh && !npc && md?.postern && posternSeen(this.scene, mesh))
      this.show(mesh, md.postern.out_to ? 'The sally port' : 'A postern');
    else if (mesh && !npc && md?.marketCross) this.show(mesh, 'Market Cross & Notice Board');
    else if (mesh && !npc && md?.townWell) this.show(mesh, 'Town Well');
    else handled = false;
    if (handled || (mesh && npc)) {
      this.extraPicker?.(true);
      if (!handled) this.hide();
      return;
    }
    const ex = this.extraPicker?.(false);
    if (ex) this.show(ex.node, ex.text, 4);
    else this.hide();
  }

  private show(node: AbstractMesh | TransformNode, name: string, lift = 0): void {
    if (this.linked !== node) {
      this.label.linkWithMesh(node as AbstractMesh);
      this.linked = node;
    }
    this.label.linkOffsetY = -scaledLift(NAME_LIFT + lift);
    this.label.text = name.toUpperCase();
    if (!this.label.isVisible) {
      this.label.isVisible = true;
      this.onShow?.();
    }
    const canvas = this.scene.getEngine().getRenderingCanvas();
    if (canvas) canvas.style.cursor = 'pointer';
  }

  private hide(): void {
    if (!this.linked && !this.label.isVisible) return;
    this.label.isVisible = false;
    this.label.linkWithMesh(null as unknown as AbstractMesh);
    this.linked = null;
    const canvas = this.scene.getEngine().getRenderingCanvas();
    if (canvas) canvas.style.cursor = '';
  }

  dispose(): void {
    this.scene.onPointerObservable.remove(this.observer);
    this.label.dispose();
  }
}
