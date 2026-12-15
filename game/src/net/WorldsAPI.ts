const DEFAULT_BASE = 'http://127.0.0.1:8000';

// ---- world management (menus epic) -----------------------------------

export interface WorldSummary {
  id: string;
  name: string;
  status: 'generating' | 'ready' | 'failed' | 'broken';
  created_at: string;
  last_played: string | null;
  game_date?: string | null;
  wizard_params: unknown | null;
  country_style: string;
}

/** A ready-made world on the tutorial shelf (backend/tutorials/<id>). */
export interface TutorialSummary {
  id: string;
  name: string;
  wizard_params: unknown | null;
  blurb?: string | null;
}

export interface WorldsList {
  active_world_id: string | null;
  worlds: WorldSummary[];
}

/** Progress of a world being forged — poll while status is 'generating'. */
export interface GenStatus {
  status: 'generating' | 'ready' | 'failed' | 'broken';
  stage: string;
  pct: number;
  message: string;
  error?: string | null;
  log_tail?: string[];
  /** Per-stage latest label, {stage_key: message} — populated by newer
   *  backends so a poller can drive every concurrent lane's counter row
   *  live instead of only whichever lane reported last. Absent on older
   *  progress payloads; callers must fall back when it's missing. */
  stages?: Record<string, string>;
}

export interface SaveSummary {
  slot_id: string;
  name: string;
  created_at: string;
  game_date?: string | null;
  game_time?: number | null;
}

/** Everything the new-world wizard offers: names, faiths, traits, presets. */
export interface WizardOptions {
  /** This machine runs the Vulkan build: no painter, the Seal's switch is greyed. */
  portraits_blocked?: boolean;
  /** Why: 'vulkan' (an AMD build) or 'api' (the Claude API edition). */
  portraits_blocked_by?: 'vulkan' | 'api' | null;
  /** The youngest age for the lord, a consort or a taste (18 in the API edition). */
  romance_min?: number;
  male_names: string[];
  female_names: string[];
  dynasties: string[];
  religions: {
    id: string;
    name: string;
    chaplain_title?: string;
    adjective?: string;
    group?: string;
    summary?: string[];
    concubine_cap?: number;
    /** 'monogamy' | 'polygyny_4' | 'polygyny_unlimited' — gates the wives stepper. */
    marriage_type?: string;
  }[];
  traits: { groups: string[][]; independent: string[]; descriptions: Record<string, string> };
  trait_pick_limit: number;
  physical_traits: { groups: string[][]; independent: string[]; descriptions: Record<string, string> };
  physical_pick_limit: number;
  hidden_traits: { groups: string[][]; independent: string[]; descriptions: Record<string, string> };
  hidden_pick_limit: number;
  sexualities: { id: string; label: string }[];
  family_presets: { id: string; label: string; description: string }[];
  family_custom_limits: Record<string, [number, number]>;
  backstory_max_len: number;
  realm_religions: { id: string; name: string }[];
  /** The faiths a lord may keep in SECRET (marriage under strain P6) - absent
   *  on an older server, and the wizard then offers no such pick. */
  secret_religions?: { id: string; name: string; adjective?: string; group?: string; summary?: string[] }[];
  world_faith_mixes?: { id: string; label: string; description: string }[];
  ruler_tiers: { id: string; male_title: string; female_title: string; description: string }[];
  wealth_levels: { id: string; label: string; description?: string }[];
  country_styles: { id: string; label: string; enabled: boolean }[];
  scandal_levels: { id: string; label: string; description?: string }[];
  marital_statuses: { id: string; label: string }[];
  castle_names: string[];
  map_defaults: Record<string, number>;
  map_limits: Record<string, [number, number]>;
  defaults: unknown;
  /** The appearance catalogue (physique.AXES, plans/appearance.md "Contract").
   *  Absent on a server from before the appearance epic — the wizard's
   *  Appearance step then offers no controls. `weight_kg` is never an axis. */
  appearance_axes?: AppearanceAxis[];
  /** The coupling and trait bans as DATA — the server's own allowed()
   *  evaluates these same rows, so the wizard's greying cannot drift from the
   *  forge's gate. Evaluated in ui/menu/appearance.ts; never mirrored by hand. */
  appearance_rules?: AppearanceRule[];
  /** The lord's tastes (M5): what the dropdowns offer. */
  tastes?: TasteOptions;
}

/** One pickable physical field. Height's values are centimetres (numbers). */
export interface AppearanceAxis {
  key: string;
  label: string;
  group: 'build' | 'face' | 'colouring' | 'facial_hair';
  kind: 'ordinal' | 'categorical';
  /** In order (an ordinal scale runs low to high). */
  values: (string | number)[];
  /** Which sexes the field applies to ('Male' | 'Female'). */
  sexes: string[];
  /** The youngest age the field applies at; null = every age. */
  min_age: number | null;
}

/**
 * One row of the server's appearance rules. Two shapes (the contract):
 *   coupling — `{if: {field, in}, ban: {field, values}, reason}`: while
 *              `if.field` holds a value in `in`, `ban.field` may not hold any
 *              of `values`.
 *   trait    — `{trait, locks: {field: value}, reason}`: a soul with the trait
 *              has `field` forced to `value` (null = the trait decides it
 *              outright); the wizard shows the field locked with the reason.
 */
export interface AppearanceRule {
  if?: { field: string; in: (string | number)[] };
  ban?: { field: string; values: (string | number)[] };
  trait?: string;
  locks?: Record<string, string | number | (string | number)[] | null>;
  reason?: string;
}

/** What the tastes dropdowns offer (M5). */
export interface TasteOptions {
  body_types: { key: string; label: string }[];
  hair: { key: string; label: string }[];
  /** The youngest age a taste may name (16). */
  age_min: number;
}

/** The die's value on a taste: fate picks a real value AT THE FORGE, and it
 *  binds (user, 2026-09-30). The server resolves it (physique.resolve_tastes). */
export const TASTE_FATE = 'random';
export type TasteFate = typeof TASTE_FATE;

/** The lord's tastes, as sent. A key ABSENT = no preference (today's forge);
 *  'random' = fate's pick at the forge; anything else = his choice. */
export interface PlayerTastes {
  body_type?: string; // a body-type key, or 'random'
  hair?: string; // a hair key, or 'random'
  age_min?: number | TasteFate;
  age_max?: number | TasteFate;
}

/** The wizard's answers, handed to the forge. */
export interface NewWorldRequest {
  world_name: string;
  seed: number | null;
  map?: Partial<{
    width: number;
    height: number;
    num_counties: number;
    num_duchies: number;
    num_kingdoms: number;
  }>;
  player: {
    first_name: string;
    dynasty: string;
    age: number;
    gender: 'Male' | 'Female';
    marital_status: string;
    religion_id: string;
    /** A faith kept in SECRET under the public one (marriage under strain P6):
     *  '' or absent = none. world_params validates it against the server's
     *  secret_religions and refuses one equal to religion_id. */
    secret_religion_id?: string;
    family_preset: string;
    family_custom: {
      father: boolean;
      mother: boolean;
      brothers: number;
      sisters: number;
      children: number;
      /** LEGACY — the consort step's household owns this now; a returned
       *  draft forged before that step may still carry it. */
      concubines?: number;
      /** A sibling who shared your very birth. */
      twin?: 'none' | 'brother' | 'sister';
      /** Kin ages ("forge your own" only). null / absent = "Random": fate
       *  rolls it as before. A dead parent's age is the age they would be at
       *  the start date. The rules live in ui/menu/kinAges.ts (client) and
       *  backend/db/kin_ages.py (the forge's mirror). */
      father_age?: number | null;
      mother_age?: number | null;
      /** One entry per brother / sister / child — length == the count. */
      brother_ages?: (number | null)[];
      sister_ages?: (number | null)[];
      child_ages?: (number | null)[];
      /** Who each child is by (the wizard book): null = fate, "spouse",
       *  "wife:K" / "concubine:K" (1-based), or "lover" (at most one). */
      child_parents?: (string | null)[];
      /** The lover's child: known to the court, kept secret, or null = fate. */
      lover_child_known?: 'public' | 'secret' | null;
    };
    traits: string[];
    physical_traits: string[];
    hidden_traits: string[];
    /** "None" in Buried truths: no secret at all. Never sent with hidden_traits. */
    no_secrets?: boolean;
    sexuality: string;
    backstory: string;
    spouse: { first_name: string; age: number | null };
    /** The consort step's household — doctrine-gated by the player's faith. */
    household: {
      extra_wives: number;
      concubines: number;
      /** One age per further wife / concubine (length == the count); null =
       *  "Random", fate rolls it. */
      wife_ages?: (number | null)[];
      concubine_ages?: (number | null)[];
    };
    realm_religion_id: string;
    ruler_tier: 'Count' | 'Duke' | 'King';
    starting_wealth: string;
    capital_name: string;
    country_style: string;
    /** How much the realm has to confess — the step-4b scandal roll. */
    scandal_level: string;
    /** The Tastes page's "Past loves": 'fate' (default; absent reads as it)
     *  lets the forge give the lord an old courtship or a one-night stand;
     *  'lovers' also gives the lord at least one lover at the start, wherever
     *  anyone could be; 'none' forges no romantic past and no starting lover. */
    romantic_past?: 'fate' | 'lovers' | 'none';
    /** The Appearance step's picks: axis key → value (height in cm). A field
     *  left at "Random" is ABSENT, never sent as 'random'; the whole object is
     *  absent when nothing is picked (plans/appearance.md M4). */
    appearance?: Record<string, string | number>;
    /** The lord's tastes (M5). Absent / all-Any = today's lover picks. */
    tastes?: PlayerTastes;
  };
  enrich?: boolean;
  /** Paint faces for the souls the player meets. A world-birth choice (the kin
   *  and council are painted at the forge, before the intro is ever read). */
  portraits?: boolean;
  /** Kin married off at the start: the lord's and the liege's grown siblings
   *  and children wed into other houses at first boot. A world-birth choice. */
  kin_marriages?: boolean;
  /** How the geography painter spreads the faiths across the map. */
  world_faith_mix?: string;
}

/**
 * Client for the worlds/saves/wizard endpoints (menus epic). Kept apart
 * from BackendAPI: these calls manage which world EXISTS, not what happens
 * inside it. Errors carry `status` — a 404 here means a legacy backend
 * that predates the worlds API.
 */
export class WorldsAPI {
  readonly base: string;

  constructor(base?: string) {
    this.base = base ?? new URLSearchParams(location.search).get('backend') ?? DEFAULT_BASE;
  }

  private async json<T>(method: string, path: string, body?: unknown): Promise<T> {
    const res = await fetch(`${this.base}${path}`, {
      method,
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      // The server's own reason (a refused restore says WHY, 2026-11-03) is what
      // the menu shows; the bare status line only when there is none.
      let detail = '';
      try {
        const j = (await res.json()) as { detail?: unknown };
        if (typeof j?.detail === 'string') detail = j.detail;
      } catch {
        /* no JSON body */
      }
      const err = new Error(detail || `${method} ${path} → HTTP ${res.status}`) as Error & {
        status?: number;
      };
      err.status = res.status;
      throw err;
    }
    if (res.status === 204) return undefined as T; // DELETE — no body
    return (await res.json()) as T;
  }

  // ---- worlds ---------------------------------------------------------

  list(): Promise<WorldsList> {
    return this.json('GET', '/api/worlds');
  }

  /** Begin forging a world (202 — poll genStatus for progress). */
  create(body: NewWorldRequest): Promise<{ world_id: string }> {
    return this.json('POST', '/api/worlds', body);
  }

  genStatus(id: string): Promise<GenStatus> {
    return this.json('GET', `/api/worlds/${encodeURIComponent(id)}/gen-status`);
  }

  cancelGen(id: string): Promise<{ status: string }> {
    return this.json('POST', `/api/worlds/${encodeURIComponent(id)}/gen-cancel`);
  }

  /** Make a world THE world (202 — the backend swaps stores and restarts). */
  activate(id: string): Promise<{ restarting: boolean }> {
    return this.json('POST', `/api/worlds/${encodeURIComponent(id)}/activate`);
  }

  active(): Promise<{
    world_id: string | null;
    name?: string;
    intro_pending?: boolean;
    open_world_id?: string | null;
    boot_id?: string;
    tutorial_of?: string | null;
  }> {
    return this.json('GET', '/api/worlds/active');
  }

  /** A shipped world's chronicle has begun: clear its intro_pending marker. */
  introSeen(): Promise<{ ok: boolean }> {
    return this.json('POST', '/api/worlds/active/intro-seen');
  }

  /**
   * Close the realm properly — the backend folds the wal into world.kuzu,
   * stops Gemma, and exits. Resolves once the shutdown is UNDERWAY, not once
   * it is finished: the server answers and then exits a beat later, so the
   * connection dies either way and a thrown fetch here is expected, not a
   * failure. Never let it reject — the window still has to close.
   */
  async quit(): Promise<void> {
    try {
      await this.json('POST', '/api/quit', { client_port: Number(location.port) || 5173 });
    } catch {
      /* the server hung up on its way out — that is the success case too */
    }
  }

  remove(id: string): Promise<void> {
    return this.json('DELETE', `/api/worlds/${encodeURIComponent(id)}`);
  }

  /** The tutorial shelf: ready-made worlds that always start fresh. */
  tutorials(): Promise<{ tutorials: TutorialSummary[] }> {
    return this.json('GET', '/api/tutorials');
  }

  /** Copy a tutorial template into a NEW world (the template is untouched);
   *  enter the returned id like any world. */
  startTutorial(id: string): Promise<{ world_id: string; name: string }> {
    return this.json('POST', `/api/tutorials/${encodeURIComponent(id)}/start`);
  }

  // ---- saves ----------------------------------------------------------

  saves(id: string): Promise<{ saves: SaveSummary[] }> {
    return this.json('GET', `/api/worlds/${encodeURIComponent(id)}/saves`);
  }

  createSave(id: string, name: string): Promise<SaveSummary> {
    return this.json('POST', `/api/worlds/${encodeURIComponent(id)}/saves`, { name });
  }

  restoreSave(id: string, slotId: string): Promise<{ restarting?: boolean }> {
    return this.json(
      'POST',
      `/api/worlds/${encodeURIComponent(id)}/saves/${encodeURIComponent(slotId)}/restore`,
    );
  }

  deleteSave(id: string, slotId: string): Promise<void> {
    return this.json(
      'DELETE',
      `/api/worlds/${encodeURIComponent(id)}/saves/${encodeURIComponent(slotId)}`,
    );
  }

  // ---- wizard ---------------------------------------------------------

  options(): Promise<WizardOptions> {
    return this.json('GET', '/api/wizard/options');
  }
}
