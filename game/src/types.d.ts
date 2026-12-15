import type { MapBaseInfo, TierName, TierParams } from './core/SceneManager';
import type { PerfStats } from './core/PerfHUD';

declare global {
  /**
   * Debug/automation API exposed on `window`. This is the contract the
   * Playwright observability harness (game/test/) drives — it is how an AI
   * agent (or a human in devtools) sees and steers the client cheaply.
   */
  interface SovereignDebugAPI {
    ready: boolean;
    version: string;
    /** Menu system (menus epic): inspect/drive the screen-flow state machine. */
    menu: {
      screen: () => string | null;
      open: (screen: string, opts?: unknown) => void;
      pause: () => void;
      resume: () => void;
    };
    tier: () => TierName | null;
    goto: (tier: TierName, params?: TierParams) => Promise<void>;
    /** Non-destructive map overlay (frozen ground base beneath overworld/county). */
    mapOverlay: {
      active: () => boolean;
      info: () => MapBaseInfo | null;
      returnToBase: () => Promise<boolean>;
      commit: () => void;
    };
    /** In-game tutorial & Royal Codex harness hooks (registered via registerTutorialDebug). */
    tutorial?: Record<string, unknown>;
    /** Re-aim the intro spotlight camera at a soul already in the loaded room;
     *  returns false when they aren't on screen (caller should reload). */
    spotlightFocus: (cid: string) => boolean;
    /** Open an action-wheel ring at the screen centre through the game's own
     *  builders (look bench). `stage` overlays a state: {adult, inFight, tend,
     *  seize, pair, title}. False when nothing could be opened. */
    wheel: (kind: 'person' | 'self' | 'object' | 'body', id?: string,
            stage?: Record<string, unknown>) => boolean;
    /** The souls on show and the room's furnishings the wheel may name. */
    wheelTargets: () => { npcs: { id: string; name: string }[]; stations: { id: string; name: string | null }[] } | null;
    /** Open anyone's dossier card — what the player knows of them. */
    dossier: (cid: string) => Promise<void>;
    stats: () => PerfStats;
    /** Raw scene handle for harness-side render forensics (probe specs only). */
    scene: () => unknown;
    /** The parley window (the folio), raw — for look specs that stage a
     *  state (an offer, a bind) the no-LLM harness cannot reach. */
    dialogue: () => unknown;
    journalItem: (itemId: string) => Promise<void>;
    /** A shop's counter by its structure id (look specs: the clothes counter). */
    trade: (structureId: string, title?: string) => void;
    /** The post house's "Hire a rider" or the stables' "Stable a horse" window (look specs). */
    townService: (what: 'post' | 'stables') => void;
    camera: () => {
      alpha: number;
      beta: number;
      radius: number;
      target: [number, number, number];
      /** Depth range. A starved one is what z-tearing looks like. */
      minZ: number;
      maxZ: number;
      depthRatio: number;
    } | null;
    /** What the light is doing right now, or null if the scene has no
     *  atmosphere (which also catches a `scene.metadata = {}` clobber). */
    atmos: () => {
      minute: number;
      night: number;
      sunDir: [number, number, number];
      sunColor: [number, number, number];
      sunIntensity: number;
      skyIntensity: number;
      ambient: [number, number, number];
      horizon: [number, number, number];
      clearColor: [number, number, number];
      exposure: number;
      version: number;
    } | null;
    meshes: () => Array<{
      name: string;
      verts: number;
      enabled: boolean;
      visible: boolean;
      pickable: boolean;
      material: string | null;
    }>;
    textures: () => Array<{ name: string; ready: boolean; size: { width: number; height: number } }>;
    mapMode: (mode?: 'terrain' | 'kingdom' | 'duchy' | 'county') => string;
    tick: (minutes?: number, demoJourney?: boolean) => Promise<unknown | null>;
    /** Wait out a span (minutes) in day-sized strides, like the Wait button.
     *  Name an activity for an OCCUPIED wait (drift + vignette, deed M5). */
    wait: (minutes: number, activity?: string) => Promise<void>;
    view: (x: number, z: number, radius?: number, alpha?: number) => void;
    probe: (x: number, z: number) => { mesh: string | null; y: number | null } | null;
    /** What a pointer pick at this SCREEN pixel would hit (probe aiming). */
    pickAt: (x: number, y: number) => { mesh: string | null; cid: string | null } | null;
    /** WORLD point -> screen pixel under the live camera (null off-screen). */
    project: (x: number, y: number, z: number) => { x: number; y: number } | null;
    /** A named mesh's world position (null if absent/disabled). */
    meshWorld: (name: string) => { x: number; y: number; z: number } | null;
    /** Open the map-table trip planner (travel epic). */
    planTrip: () => void;
    /** Events feed: a toast, or a sticky prompt when `sticky` is given (look bench). */
    notice: (text: string, sticky?: { key: string; labels: string[] }) => void;
    /** The player's own wisp (movement overhaul): world position and its
     *  screen projection — the harness's anchor for walk assertions. */
    player: {
      world: () => { x: number; z: number } | null;
      screen: () => { x: number; y: number } | null;
    };
    /** Follow mode (travel epic M4): probe hooks around core/followMode. */
    follow: {
      target: () => { cid: string; name: string } | null;
      start: (cid: string, name: string) => void;
      stop: () => void;
      /** Screen-space position of a wisp (for a real right-click) or null. */
      screenOf: (cid: string) => { x: number; y: number } | null;
      /** World distance player-wisp → that soul's wisp, or null. */
      gap: (cid: string) => number | null;
      /** World-space position of a wisp (for camera aiming) or null. */
      worldOf: (cid: string) => { x: number; z: number } | null;
    };
    help: () => string;
  }

  interface Window {
    __sovereign: SovereignDebugAPI;
    /** Interior live-scene hooks (set while an interior with a live roster is active). */
    __sovereignTalk?: (npcId?: string) => Promise<boolean>;
    /** crime-flow FR3, the game's own door (the case page's "Speak with them now"): a talk with
     *  `npcId` ONLY if they stand with him now - walk up and speak, or bring them into the talk
     *  he is in; false (nothing done) otherwise. Never a stand-in, never a step across rooms.
     *  Set by the interior and the street tiers, deleted with their scene. */
    __sovereignTalkHere?: (npcId: string) => Promise<boolean>;
    /** Walk into a room by id, the same path a right-click takes (probes). */
    __sovereignEnterRoom?: (roomId: string) => Promise<boolean>;
    __sovereignSay?: (message: string) => Promise<string>;
    /** Floor-strip probes: the last bidding round handed to the panel, and
     *  whether the debug gate was open when it was drawn. */
    __sovereignLastBids?: Record<string, unknown> | null;
    __sovereignDebugOn?: boolean;
    /** Take to bed: opens the wake-hour question (probes drive it directly). */
    __sovereignSleep?: (station?: string, suggest?: number | null) => void;
    __sovereignRosterReady?: boolean;
    /** Valet epic: is this cid settled at a corner post right now? */
    __sovereignPageCorner?: (cid: string) => boolean;
    /** World-clock probes: the player's odometer, without racing frames. */
    __sovereignWalkMeter?: {
      metres: () => number;
      ticks: () => number;
      moving: () => boolean;
      pending: () => boolean;
      flush: () => Promise<void>;
    };
    /** Arrival-placement probes: the room graph, and the walk a door click
     *  performs. Reads only, plus the one walk — nothing the player lacks. */
    __sovereignWalkProbe?: {
      anchor: () => { x: number; z: number } | null;
      inFlight: () => boolean;
      stop: () => boolean;
      live: () => number;
      served: () => number;
      adjacent: () => { rows: number; occupants: number; cues: number; thru: number };
      room: () => string | null;
      follow: (cid: string, name: string, destRoomId?: string) => void;
      following: () => string | null;
      path: (from: string, to: string) => string[];
      door: (a: string, b: string) => { x: number; z: number; stair: boolean } | null;
      inRoom: (roomId: string, x: number, z: number) => boolean;
      toRoom: (roomId: string) => Promise<boolean>;
    };
    /** World-clock probes: the tick-move smear, and the held breath. */
    __sovereignBlinks?: {
      active: () => number;
      started: () => number;
      /** Live bodies with a walk in flight (the Blink is retired: every move walks). */
      walking: () => number;
      stir: () => number;
    };
    /** Look bench (bind rigs): force a two-body hold's shape client-side
     *  and let the tier stage it. `on` names the body sitting ON the other;
     *  `place` stands a body first at [x, z, faceYaw?]; `stations` stages a
     *  body onto [stationId, kind] before the hold is applied. */
    __sovereignBinds?: {
      stations: () => Array<{
        id: string; kind: string; name: string; x: number; y: number; z: number;
        surfaceY: number; faceYaw: number;
        seat: { x: number; z: number; surfaceY: number; faceYaw: number } | null;
        occupant: string | null;
      }>;
      bodies: () => Record<string, { x: number; y: number; z: number; pose: string }>;
      stage: (spec: {
        a: string; b: string;
        verb?: string | null; variant?: string | null;
        by?: 'a' | 'b' | null; on?: 'a' | 'b' | null; nature?: string | null;
        away?: 'a' | 'b' | null;
        place?: { a?: [number, number, number?]; b?: [number, number, number?] };
        stations?: { a?: [string, string]; b?: [string, string] };
      }) => { ok: boolean; why?: string };
      /** Look bench (street-bodies): stage one body's posture through the
       *  tier's own parley-turn staging — `pose` is a turn's ActPose. */
      turnPose: (cid: string, pose: {
        asset_id: string | null; asset_name: string; verb: string;
        station_id?: string | null; kind?: string | null; noop?: boolean;
        ground?: 'ground' | 'floor' | null;
      }) => { ok: boolean; why?: string };
      clear: () => void;
    };
    /** Walk to a floor point, the same path a left-click takes (probes). */
    __sovereignWalkTo?: (x: number, z: number) => void;
    /** Body epic probes: every live body + any body standing inside a
     *  furnishing's footprint (judged in the drawn-yaw frame). */
    __sovereignBodies?: () => {
      bodies: Array<{
        id: string; x: number; y: number; z: number; pose: string;
        h: number; form: string;
        station: { id: string; kind: string; name: string } | null;
      }>;
      intrusions: Array<{
        id: string; pose: string; prop: string; assetId: string; depth: number;
        station: string | null;
      }>;
    };
    /** Counts interior boots that needed the travel(structure) resync —
     *  the movement probes assert it stays at zero for honest entries. */
    __sovereignEntranceFallbacks?: number;
    /** Road-tier harness hook (set while the riding column is on screen). */
    __sovereignRoadTalk?: (npcId?: string) => string | null;
    /** War-field harness hook: the WarBar's last-seen phase (war epic M6). */
    __sovereignFieldPhase?: () => string | null;
    /** Leaguer harness hook: the WarBar's second lane (war epic M8). */
    __sovereignLeaguerPhase?: () => string | null;
    /** Walking-interjection harness hook (set while a parley is open):
     *  force one probe of /api/parley/interject; resolves to "spoke". */
    __sovereignInterject?: () => Promise<boolean>;
  }
}

export {};
