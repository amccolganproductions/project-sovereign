/**
 * WorldWizard — the New Game rite, set as a BOOK of eleven chapters
 * (plans/wizard-book.md): The Realm · Your Faith · The Lord · The Consort ·
 * The Household · The Family · The Kin · The Soul · The Body · The Tastes ·
 * The Seal. Every option catalogue (names, faiths, traits, presets, the
 * appearance axes and their rules) comes from GET /api/wizard/options —
 * nothing is hardcoded client-side, so the generator stays the single source
 * of truth.
 *
 * This module is the CONTROLLER: the draft, the options, the dice, the forge.
 * The view is ./book/ — BookShell draws the frame and turns the pages, and
 * each page lives in its own file under ./book/pages/ (its contract is
 * ./book/types.ts). Pages see only a PageCtx and change only the draft.
 *
 * The draft is shaped exactly like NewWorldRequest and outlives a failed
 * forge: it rides into GenerationScreen via opts, and "Back to the Wizard"
 * hands it back through mm.show('wizard', { draft }) — mount() restores
 * every field with all pages unlocked, landing on the Seal.
 *
 * Two kinds of dice: the small die beside a field rerolls THAT field; the
 * left page's "Roll the Dice" fills only what is still empty on the current
 * page and never overwrites anything the player typed.
 */
import { el, btn } from './dom';
import type { MenuManager } from './MenuManager';
import type { NewWorldRequest, WizardOptions } from '../../net/WorldsAPI';
import { clearChildParents, clearFamilyAges, setRomanceMin, syncKinArrays } from './kinAges';
import { appearancePayload, lookCtx, tastesPayload } from './appearance';
import { BookShell } from './book/BookShell';
import type { DiceField, PageId } from './book/types';
import { PAGES } from './book/pages';
import { clampHousehold, pickOne as pick } from './book/draft';

export interface WizardOpts {
  /** A draft to restore — the one a failed generation handed back. */
  draft?: NewWorldRequest;
}

export class WorldWizard {
  private host!: HTMLElement;
  private options!: WizardOptions;
  private draft!: NewWorldRequest;
  private shell: BookShell | null = null;

  constructor(private readonly mm: MenuManager) {}

  mount(host: HTMLElement, opts?: unknown): void {
    this.host = host;
    void this.load((opts as WizardOpts | undefined)?.draft);
  }

  /** Fetch the option rolls; the whole wizard waits on them. */
  private async load(initial?: NewWorldRequest): Promise<void> {
    const wrap = el('div', 'mm-home');
    const status = el('div', 'mm-status mm-status-live', 'The heralds are fetching the rolls…');
    wrap.append(el('div', 'mm-title mm-title-small', 'Forge a New World'), el('div', 'mm-rule'), status);
    this.host.innerHTML = '';
    this.host.append(wrap);

    let o: WizardOptions;
    try {
      o = await this.mm.ctx.worlds.options();
    } catch (err) {
      if (this.mm.screen !== 'wizard') return;
      status.classList.remove('mm-status-live');
      status.textContent = `The rolls would not open — is the backend awake? (${String(err)})`;
      const nav = el('div', 'mm-nav');
      const retry = btn('mm-btn', 'Retry');
      retry.addEventListener('click', () => void this.load(initial));
      const ret = btn('mm-btn mm-btn-ghost', 'Return');
      ret.addEventListener('click', () => this.mm.show('start'));
      nav.append(retry, ret);
      wrap.append(nav);
      return;
    }
    if (this.mm.screen !== 'wizard') return;

    this.options = o;
    setRomanceMin(o.romance_min);
    this.draft = this.freshDraft();
    if (initial) {
      this.draft = {
        ...this.draft,
        ...initial,
        map: { ...this.draft.map, ...(initial.map ?? {}) },
        player: {
          ...this.draft.player,
          ...initial.player,
          // A draft forged before the consort step carries no household —
          // it must still get the fresh default, not undefined.
          household: { ...this.draft.player.household, ...(initial.player?.household ?? {}) },
        },
        enrich: true,
      };
    }
    this.host.innerHTML = '';
    this.shell = new BookShell({
      draft: this.draft,
      options: o,
      pages: PAGES,
      normalise: () => this.normalise(),
      rollField: (f) => this.rollField(f),
      rollPage: (id) => this.rollPage(id),
      canRollPage: (id) => this.canRollPage(id),
      forge: () => this.forge(),
    });
    // A returned draft already passed every page: all open, on the Seal.
    this.shell.mount(this.host, initial ? 'seal' : 'realm', !!initial);
  }

  /** A blank draft seeded from the backend's own defaults. */
  private freshDraft(): NewWorldRequest {
    const o = this.options;
    const dp = (o.defaults as { player?: Partial<NewWorldRequest['player']> } | null)?.player ?? {};
    return {
      world_name: '',
      // Pinned null — the wizard no longer offers a seed, but the request
      // shape and the forge's params.seed path are left exactly as they were.
      seed: null,
      map: {
        num_counties: o.map_defaults.num_counties,
        num_duchies: o.map_defaults.num_duchies,
        num_kingdoms: o.map_defaults.num_kingdoms,
      },
      player: {
        first_name: '',
        dynasty: '',
        age: dp.age ?? 25,
        gender: dp.gender ?? 'Male',
        marital_status: dp.marital_status ?? o.marital_statuses[0]?.id ?? 'random',
        religion_id: dp.religion_id ?? o.religions[0]?.id ?? '',
        family_preset: dp.family_preset ?? o.family_presets[0]?.id ?? 'random',
        // Kin ages start "Random" (null) — fate rolls each until a stepper picks one.
        // The father starts DEAD (user, 2026-09-29): the lord usually rules
        // because his father died. Ticking "Father lives" brings him back.
        family_custom: {
          father: false, mother: true, brothers: 0, sisters: 0, children: 0, concubines: 0, twin: 'none',
          father_age: null, mother_age: null, brother_ages: [], sister_ages: [], child_ages: [],
        },
        traits: [],
        physical_traits: [],
        hidden_traits: [],
        sexuality: 'random',
        backstory: '',
        spouse: { first_name: '', age: null },
        household: { extra_wives: 0, concubines: 0, wife_ages: [], concubine_ages: [] },
        realm_religion_id: dp.realm_religion_id ?? 'rel_norse',
        ruler_tier: dp.ruler_tier ?? 'Count',
        starting_wealth: dp.starting_wealth ?? o.wealth_levels[0]?.id ?? '',
        capital_name: '',
        country_style: dp.country_style ?? o.country_styles.find((c) => c.enabled)?.id ?? 'default',
        // 'ordinary' by name, NOT scandal_levels[0] — the levels read
        // sleepy/ordinary/lurid, and [0] would quietly forge every default
        // world sleepy. The named default is the 0.15 the forge always used.
        scandal_level: dp.scandal_level ?? 'ordinary',
      },
      enrich: true,
      world_faith_mix: 'historical',
    };
  }

  /**
   * Put the draft in order before any page reads it: the household the faith
   * and the marriage allow (the old Ruler step did this at render — the book
   * does it on every draw, and before the forge), and every kin-age list at
   * its count (C4; a restored draft from before kin ages carries none).
   */
  private normalise(): void {
    clampHousehold(this.draft, this.options);
    syncKinArrays(this.draft.player);
  }

  // ---- dice -----------------------------------------------------------------

  private randomWorldName(): string {
    const base = pick(this.options.castle_names);
    const suffix = pick(['', '', '', 'shire', 'mark', 'vale', 'gard', 'fell', 'reach', 'holt', 'wold', 'moor']);
    return (base + suffix).slice(0, 40);
  }

  private randomTraits(n: number): string[] {
    const t = this.options.traits;
    const pool: { trait: string; group: number }[] = [];
    t.groups.forEach((g, gi) => g.forEach((trait) => pool.push({ trait, group: gi })));
    t.independent.forEach((trait) => pool.push({ trait, group: -1 }));
    pool.sort(() => Math.random() - 0.5);
    const out: string[] = [];
    const usedGroups = new Set<number>();
    for (const { trait, group } of pool) {
      if (out.length >= n) break;
      if (group >= 0 && usedGroups.has(group)) continue;
      if (group >= 0) usedGroups.add(group);
      out.push(trait);
    }
    return out;
  }

  /** The small die beside a field — an explicit reroll of THAT field. */
  private rollField(f: DiceField): void {
    const o = this.options;
    const p = this.draft.player;
    switch (f) {
      case 'world_name':
        this.draft.world_name = this.randomWorldName();
        break;
      case 'capital_name':
        p.capital_name = pick(o.castle_names);
        break;
      case 'first_name':
        p.first_name = pick(p.gender === 'Female' ? o.female_names : o.male_names);
        break;
      case 'spouse_name':
        p.spouse.first_name = pick(p.gender === 'Female' ? o.male_names : o.female_names);
        break;
      case 'dynasty':
        p.dynasty = pick(o.dynasties);
        break;
    }
  }

  /** Pages whose Roll the Dice can fill something (the old per-step dice,
   *  following each field to the page it now lives on). */
  private canRollPage(id: PageId): boolean {
    return id === 'realm' || id === 'lord' || id === 'family' || id === 'soul';
  }

  /**
   * Roll the Dice: fill only what is still empty on this page, never
   * overwrite what the player typed. The old steps' rolls, by page:
   * I World → the world's name, and the capital (it moved here from the
   * House); the Ruler → the first name; the House → the dynasty; the Soul →
   * three traits when none are chosen. Every other page has nothing empty to
   * fill ("Random" already IS fate's). Returns what was filled.
   */
  private rollPage(id: PageId): string[] {
    const o = this.options;
    const p = this.draft.player;
    const did: string[] = [];
    switch (id) {
      case 'realm':
        if (!this.draft.world_name.trim()) {
          this.draft.world_name = this.randomWorldName();
          did.push('the realm’s name');
        }
        if (!p.capital_name.trim()) {
          p.capital_name = pick(o.castle_names);
          did.push('the capital');
        }
        break;
      case 'lord':
        if (!p.first_name.trim()) {
          p.first_name = pick(p.gender === 'Female' ? o.female_names : o.male_names);
          did.push('the lord’s name');
        }
        break;
      case 'family':
        if (!p.dynasty.trim()) {
          p.dynasty = pick(o.dynasties);
          did.push('the dynasty');
        }
        break;
      case 'soul':
        if (p.traits.length === 0) {
          p.traits = this.randomTraits(3);
          did.push('three traits');
        }
        break;
      default:
        break;
    }
    return did;
  }

  // ---- the forge --------------------------------------------------------------

  private async forge(): Promise<void> {
    const shell = this.shell;
    if (!shell) return;
    // Every page must still stand — Amend allows edits after validation. The
    // shell bounces to the first page that does not and shows its refusals.
    if (!shell.checkAll()) return;
    const d = this.draft;
    this.normalise();
    // Kin ages: every array at its count, and a preset other than "Forge
    // Your Own" sends none at all — its builder is not on the page, so no
    // age it once held may reach the forge. (Nor who each child was by.)
    syncKinArrays(d.player);
    if (d.player.family_preset !== 'custom') {
      clearFamilyAges(d.player);
      clearChildParents(d.player);
    }
    d.world_name = d.world_name.trim();
    d.player.first_name = d.player.first_name.trim();
    d.player.dynasty = d.player.dynasty.trim();
    d.player.capital_name = d.player.capital_name.trim();
    // The consort's age goes out exactly as the page shows it: a number shown
    // is the number forged (Earth 8, 2026-09-02: a consort read as 18 must
    // never walk in at 20), and "fate" shown goes out null, which the forge
    // rolls (kin_ages E2). Until 2026-09-30 an untouched consort was sent as
    // the lord's own age; the user asked for her age to start on fate like a
    // further wife's, so null is never rewritten here any more.
    // Appearance and tastes go out exactly as the contract types them: only
    // fields that apply to this lord, that no chosen trait holds, and that
    // are on their axis; Random / Any is absent, and so is an empty object.
    // (The draft itself keeps its picks — a failed forge hands it back.)
    const look = appearancePayload(lookCtx(d.player, this.options));
    const tastes = tastesPayload(d.player.tastes, this.options);
    const body: NewWorldRequest = { ...d, player: { ...d.player } };
    if (look) body.player.appearance = look;
    else delete body.player.appearance;
    if (tastes) body.player.tastes = tastes;
    else delete body.player.tastes;

    shell.say(null);
    shell.setForging(true);
    try {
      const res = await this.create(body);
      if (this.mm.screen !== 'wizard') return;
      this.mm.show('generating', { worldId: res.world_id, draft: d });
    } catch (err) {
      if (this.mm.screen !== 'wizard') return;
      const status = (err as { status?: number }).status;
      shell.setForging(false);
      if (status === 409) shell.say('Another world is already being forged — wait for it or abandon it.');
      else if (status === 422) shell.say((err as Error).message);
      else if (status === 503) shell.say((err as Error).message);
      else shell.say(`The forge did not answer — ${String(err)}`);
    }
  }

  /** POST /api/worlds directly: WorldsAPI errors carry only the status
   *  code, and a 422 here has a human-readable `detail` worth showing. */
  private async create(body: NewWorldRequest): Promise<{ world_id: string }> {
    const res = await fetch(`${this.mm.ctx.worlds.base}/api/worlds`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      let detail = '';
      try {
        detail = String(((await res.json()) as { detail?: unknown }).detail ?? '');
      } catch {
        /* the body was not JSON */
      }
      const err = new Error(detail || `POST /api/worlds → HTTP ${res.status}`) as Error & {
        status?: number;
      };
      err.status = res.status;
      throw err;
    }
    return (await res.json()) as { world_id: string };
  }
}
