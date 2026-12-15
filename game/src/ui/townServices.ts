import type { BackendAPI, HorseLook } from '../net/BackendAPI';
import type { UIOverlay } from './UIOverlay';
import { TownServicePanel, type ServiceBadge, type ServiceButton, type ServiceInlineInput, type ServiceRow } from './TownServicePanel';
import { fmtLSD } from '../core/money';
import { cap, dateText } from './folioWindow';
import { watchDressing } from './WardrobePanel';
import { departScene } from '../core/tierCrossing';
import { worldDateKey } from '../core/timeBus';
import {
  actAbandonedSite,
  barberCut,
  barberState,
  customsLedger,
  customsSearch,
  fetchSiteState,
  inspectSiteWorks,
  millMeasure,
  millState,
  passageEmbark,
  passageOptions,
  resolveSiteInjury,
  type PassageEmbarkResult,
  franchiseAppoint, franchiseClaim, franchiseState, hermitageAct, hermitageState,
  lighthouseDouse, lighthouseReadLog, lighthouseState, lighthouseSupply, type LighthouseLogEntry,
  monasteryCancelCopy, monasteryHospitality, monasteryOrderCopy, monasteryState, monasteryStudy,
  monasteryVows, outlawFence, outlawParley, outlawRaid, outlawState,
  pilgrimageAbandon, pilgrimageComplete, pilgrimageState, pilgrimageStealRelic, pilgrimageSwear,
  shipwreckAct, shipwreckState,
  estateAct, estateState, wildVerbsBarter, wildVerbsCrossing, wildVerbsInspect,
  wildVerbsRanger, wildVerbsRendezvous, wildVerbsRequisition, wildVerbsSalvage, wildVerbsShelter,
  wildVerbsStash, wildVerbsState,
  stablesHire, stablesPrimary, stablesRename, stablesReturnHired, type StablesStateDetail,
} from '../net/townServicesApi';

/**
 * The two windows a town's service counters open (Living Towns, town services II): the post house's
 * "Hire a rider" and the stables' "Stable a horse". Each reads the server's view of the place the lord
 * stands in (the server gates on his live room) and acts through it; the window holds nothing of its
 * own. One panel serves both, made on first use and mounted on the overlay's root like the trade
 * counter. They live here, not in a tier, so the look bench can open them from `window.__sovereign`.
 *
 * Towns M2 adds three more in the same window and the same hand: the mill's "Watch the measure",
 * the port's customs ledger, and the Docks' "Take ship". (The town barracks' muster opens the
 * Military book scoped to its county instead: MilitaryPanel.openMuster.)
 */
let panel: TownServicePanel | null = null;
/** The destination whose "Take ship" was pressed once and waits for the confirm (one per open). */
let shipArmed = '';

export function townServiceOpen(): boolean {
  return panel?.isOpen() ?? false;
}

export function closeTownServices(): void {
  if (panel?.isOpen()) panel.close();
}

const coinChanged = (): void => {
  window.dispatchEvent(new CustomEvent('sovereign:coin'));
};
const stablesChanged = (): void => {
  window.dispatchEvent(new CustomEvent('sovereign:stables-changed'));
};
function launchLocalHunt(
  api: BackendAPI, ui: UIOverlay, req: { site_id?: string; fort_id?: string; companion_cids?: string[] }, fallback: string,
): () => Promise<string> {
  return async () => {
    const r = await api.huntStart({ mode: 'local', ...req });
    if (!r.ok) return r.line || r.reason || fallback;
    const msg = r.line || (r.lines ?? []).join(' ') || 'You ride out to the hunting grounds.';
    ui.pushEvent(`(${msg})`);
    closeTownServices();
    window.dispatchEvent(new Event('sovereign:coin'));
    window.dispatchEvent(new Event('sovereign:gathering'));
    if (r.building_id) {
      await window.__sovereign?.goto?.('interior', { id: r.building_id });
      window.setTimeout(() => void ui.warBar.resumeGathering('hunt'), 350);
    } else {
      void ui.warBar.resumeGathering('hunt');
    }
    return msg;
  };
}

/** The postmaster's rider, at once, for a letter the lord left in this house's nook. */
export function openHireRider(api: BackendAPI, ui: UIOverlay): void {
  panel ??= new TownServicePanel(ui.root);
  panel.open('Hire a rider', async () => {
    const s = await api.postHouseState();
    if (!s.here) return { rows: [], empty: 'You are not at a post house.' };
    const rows: ServiceRow[] = (s.outbox ?? []).map((o) => ({
      title: `A letter to ${o.to_name}`,
      note: o.days > 0 ? `about ${o.days} day${o.days === 1 ? '' : 's'} on the road` : 'not far',
      price: fmtLSD(o.fee),
      button: {
        text: 'Send now',
        disabled: !s.open || (s.purse ?? 0) < o.fee,
        run: async () => {
          const r = await api.postHouseHire(o.letter_id);
          if (!r.ok) return r.reason ?? 'No rider will go.';
          ui.pushEvent(`(A rider takes your letter to ${r.to_name ?? 'them'} at once — ${fmtLSD(r.paid ?? 0)}.)`);
          return 'The rider is gone.';
        },
      },
    }));
    return {
      head: `${s.town ?? 'The post house'} · your purse ${fmtLSD(s.purse ?? 0)}`,
      rows,
      empty: 'You have left no letter here that still has a road to ride. Write one at the desk, then hire a rider for it.',
      foot: s.open ? 'A rider carries a letter at once, and the postmaster has the fee.' : (s.reason ?? ''),
    };
  }, coinChanged);
}

function horseSummary(h: HorseLook, extra?: string): string {
  const breed = h.breed_label || cap(h.breed || 'rouncy');
  const spdPct = typeof h.speed_mult === 'number' && Number.isFinite(h.speed_mult) ? Math.round((h.speed_mult - 1) * 100) : 0;
  const spd = spdPct > 0 ? `+${spdPct}% speed` : spdPct < 0 ? `${spdPct}% speed` : '';
  return [breed, h.coat || '', spd, extra || ''].filter(Boolean).join(' · ');
}

function horseBadges(h: HorseLook): ServiceBadge[] {
  const out: ServiceBadge[] = [];
  if (h.primary) out.push({ text: 'Primary', tone: 'gold' });
  if (h.is_lame) out.push({ text: dateText(h.lame_until_day) ? `Lame until ${dateText(h.lame_until_day)}` : 'Lame', tone: 'warn' });
  if (h.hired) out.push({ text: `Hired · ${fmtLSD(h.hired.rate_d)}/day`, tone: 'muted' });
  return out;
}

/** A horse of his left with the stablemaster for the night (the first night paid now, each night after
 *  it when he takes the horse back); where the town keeps no stables the inn's keeper sees to it. */
export function openStableHorses(api: BackendAPI, ui: UIOverlay): void {
  panel ??= new TownServicePanel(ui.root);
  let renamingId: string | null = null;
  panel.open('The stables', async () => {
    const s = (await api.stablesState()) as StablesStateDetail;
    if (!s.here) return { rows: [], empty: 'There are no stables here.' };
    const purse = s.purse ?? 0, canCollect = s.can_collect ?? !!s.open;
    const hireDeposit = s.hire_deposit ?? 60, hireRate = s.hire_rate ?? 8;
    const kept = s.kept ?? [], horses = s.horses ?? [], elsewhere = s.elsewhere ?? [];
    const allIds = new Set([...kept, ...horses, ...elsewhere].map((x) => x.item_id));
    if (renamingId && !allIds.has(renamingId)) renamingId = null;

    const sAct = <T extends { ok: boolean; reason?: string }>(
      call: () => Promise<T>, fail: string, ok: (r: T) => [string, string],
    ): (() => Promise<string>) => act(ui, call, fail, (r) => { stablesChanged(); return ok(r); });

    const horseRow = (
      h: HorseLook & { item_id: string; name: string },
      extraNote: string,
      leadActs: ServiceButton[],
      price?: string,
    ): ServiceRow => {
      const displayName = h.given_name || h.name;
      const open = renamingId === h.item_id;
      const pri: ServiceButton[] = h.primary ? [] : [{
        text: 'Set Primary',
        run: sAct(() => stablesPrimary(api, h.item_id), 'Could not set primary mount.', (r) => {
          const nm = r.horse?.given_name || r.horse?.name || displayName;
          return [`${nm} is now your primary mount.`, `${nm} set as primary mount.`];
        }),
      }];
      const renBtn: ServiceButton = { text: open ? 'Cancel' : 'Rename', run: async () => { renamingId = open ? null : h.item_id; return null; } };
      const inlineInput: ServiceInlineInput | undefined = open ? {
        value: displayName, placeholder: 'Horse name (2–32 chars)', maxLength: 32, submitText: 'Save name',
        cancel: () => { renamingId = null; },
        run: async (val) => {
          const r = await stablesRename(api, h.item_id, val);
          if (!r.ok) return r.reason ?? 'Could not rename that horse.';
          renamingId = null;
          const nm = r.name ?? val.trim();
          ui.pushEvent(`(You name your horse ${nm}.)`);
          emitTick();
          stablesChanged();
          return `Named ${nm}.`;
        },
      } : undefined;
      return { title: displayName, note: horseSummary(h, extraNote), price, badges: horseBadges(h), actions: [...leadActs, ...pri, renBtn], inlineInput };
    };

    const rows: ServiceRow[] = [
      ...kept.map((k) => horseRow(
        k, k.owed > 0 && k.nights > 0 ? `kept here, ${k.nights} night${k.nights === 1 ? '' : 's'} owed` : 'kept here',
        [{
          text: 'Take back', disabled: !canCollect || purse < k.owed,
          run: sAct(() => api.stablesCollect(k.item_id), 'The stablemaster will not give it up.', (r) => [
            `You take ${r.name ?? 'your horse'} back${(r.paid ?? 0) > 0 ? ` — ${fmtLSD(r.paid ?? 0)} for its keep` : ''}.`,
            'Your horse is out of its stall.',
          ]),
        }],
        k.owed > 0 ? fmtLSD(k.owed) : undefined,
      )),
      ...horses.map((h) => horseRow(
        h, h.hired ? `hired from ${h.hired.town || 'the stables'}` : 'with you',
        [
          {
            text: 'Stable it', disabled: !s.open || purse < (s.fee ?? 0),
            run: sAct(() => api.stablesStable(h.item_id), 'The stablemaster will not take it.', (r) => [
              `You leave ${r.name ?? 'your horse'} in the stable for the night — ${fmtLSD(r.paid ?? 0)}.`,
              'It is led away to a stall.',
            ]),
          },
          ...(h.hired ? [{
            text: 'Return hired', disabled: !s.open,
            run: sAct(() => stablesReturnHired(api, h.item_id), 'The stablemaster will not settle that hire.', (r) => {
              const settle = (r.refund ?? 0) > 0 ? `${fmtLSD(r.refund ?? 0)} deposit returned`
                : (r.paid ?? 0) > 0 ? `${fmtLSD(r.paid ?? 0)} balance paid` : 'deposit settled in full';
              return [`You return ${r.name ?? 'the hired mount'} after ${r.days ?? 1} day${(r.days ?? 1) === 1 ? '' : 's'} — ${settle}.`, `Hired mount returned (${settle}).`];
            }),
          }] : []),
        ],
        fmtLSD(s.fee ?? 0),
      )),
      ...elsewhere.map((e) => horseRow(e, `left at the stables of ${e.town || e.stable_town || 'another town'}`, [])),
      {
        title: 'Hire a mount',
        note: `Rouncy · ${fmtLSD(hireDeposit)} refundable deposit · ${fmtLSD(hireRate)}/day`,
        price: fmtLSD(hireDeposit),
        button: {
          text: 'Hire mount', disabled: !s.open || purse < hireDeposit,
          run: sAct(() => stablesHire(api), 'No mount is for hire right now.', (r) => [
            `You hire ${r.name ?? 'a riding horse'} — ${fmtLSD(r.deposit ?? hireDeposit)} deposit, ${fmtLSD(r.rate_d ?? hireRate)} a day.`,
            `Hired ${r.name ?? 'a mount'}.`,
          ]),
        },
      },
    ];
    const foot = !s.open
      ? `${s.reason ?? ''}${canCollect && kept.length ? ' Stabled horses may still be collected.' : ''}`.trim()
      : (allIds.size === 0 ? 'You own no horses yet — buy one at the stalls or hire a mount here.' : '');
    return {
      head: `${s.name ?? 'The stables'}${s.town ? `, ${s.town}` : ''} · ${fmtLSD(s.fee ?? 0)} a night · your purse ${fmtLSD(purse)}`,
      rows,
      empty: 'You have no horse to stable. Buy one at the stalls.',
      foot,
    };
  }, coinChanged);
}

/** "1 day's sailing", "3 days' sailing". */
const sailing = (n: number): string => (n === 1 ? "a day's sailing" : `${n} days' sailing`);

/** What an HTTP refusal carried (`detail: {reason, message}`, or a bare string), else ''. */
function refusalText(err: unknown): string {
  const d = (err as { detail?: { message?: string } | string } | null)?.detail;
  return (typeof d === 'string' ? d : d?.message) ?? '';
}

/** THE MILL'S MEASURE (towns M2/P1): inside a town or village mill, the lord watches the miller
 *  weigh out the flour, once a day at each mill. The server rolls it from the same store as the
 *  week's market crimes and says only the facts: true or short, and whether a case opened (his
 *  own county) or he has seen it and may tell it (another lord's). The lines here are narration
 *  of what he saw — never words in the miller's mouth. */
export function openMillMeasure(api: BackendAPI, ui: UIOverlay): void {
  panel ??= new TownServicePanel(ui.root);
  panel.open('The measure', async () => {
    const s = await millState(api);
    if (!s.here) return { rows: [], empty: s.reason || 'There is no mill counter here.' };
    const miller = s.miller?.name || 'the miller';
    const place = [s.name, s.town].filter(Boolean).join(', ');
    return {
      head: `${place || 'The mill'}${s.own_county ? ' · your county' : ''}`,
      rows: [
        {
          title: 'Watch the measure',
          note: s.watched_today ? 'watched today' : `stand by while ${miller} weighs out the flour`,
          button: {
            text: 'Watch',
            disabled: !s.can_watch,
            run: async () => {
              const r = await millMeasure(api, s.structure_id);
              if (!r.ok) return r.reason || 'There is no measure to watch.';
              if (!r.found) {
                ui.pushEvent(`(You watch ${miller} at the scales. The measure is full and honest.)`);
                return 'The measure is full and honest.';
              }
              if (r.own_county && r.case) {
                ui.pushEvent(`(You watch ${miller} at the scales. The measure is short; the case is entered on your hall roll.)`);
                return 'The measure is short. The case is on your hall roll.';
              }
              ui.pushEvent(`(You watch ${miller} at the scales. The measure is short. You hold no court in this county, but you saw it, and may tell it.)`);
              return 'The measure is short. You hold no court here; you may tell what you saw.';
            },
          },
        },
      ],
      foot: s.can_watch ? 'Once a day at each mill.' : (s.reason || ''),
    };
  });
}

/** THE PORT'S LEDGER (towns M2/P3): inside a Customs House, Port Authority or Docks of his OWN
 *  county, with its officer at the desk, the cogs landed here lately and what each paid; any one
 *  of them may be searched, once. A strange lord sees no ledger; the server's reason says why. */
export function openCustomsLedger(api: BackendAPI, ui: UIOverlay): void {
  panel ??= new TownServicePanel(ui.root);
  panel.open('The customs ledger', async () => {
    const s = await customsLedger(api);
    if (!s.ok) return { rows: [], empty: s.reason || 'There is no customs ledger here.' };
    const rows: ServiceRow[] = (s.entries ?? []).map((e) => {
      const when = e.days_ago === 0 ? 'today' : e.days_ago === 1 ? 'yesterday' : dateText(e.day) || `${e.days_ago} days ago`;
      const paid = e.exempt && e.customs_d === 0 ? 'exempt' : `${e.customs_s} paid`;
      const searched = e.outcome === 'smuggled'
        ? 'searched: unpaid wares found, a case is entered'
        : e.outcome === 'clean' ? 'searched: the hold matched' : '';
      return {
        title: `${e.master_name}'s cog, ${when}`,
        note: [e.cargo || 'cargo not recorded', paid, searched].filter(Boolean).join(' · '),
        button: e.searched
          ? undefined
          : {
              text: 'Search this cargo',
              disabled: !e.searchable,
              run: async () => {
                const r = await customsSearch(api, s.structure_id, e.landing_id);
                if (!r.ok) return r.reason || 'The hold cannot be searched.';
                const who = r.master_name || e.master_name;
                if (r.smuggled) {
                  ui.pushEvent(`(${who}'s hold is opened before you. Wares are found that paid no customs; a smuggling case is entered for the hall.)`);
                  return 'Unpaid wares were found. A case is entered.';
                }
                ui.pushEvent(`(${who}'s hold is opened before you. It matches the manifest.)`);
                return r.message || 'The hold matches the manifest.';
              },
            },
      };
    });
    const officer = s.officer?.name ? ` · ${s.officer.name} keeps the ledger` : '';
    return {
      head: `${s.town_name || s.structure_name || 'The port'}${officer}`,
      rows,
      empty: 'No ship has landed here lately.',
      foot: 'Each landing may be searched once.',
    };
  });
}

/** TAKE SHIP (towns M2/P4, the boarding panel): inside the Docks of an active port with the
 *  dockmaster there, the ports on these waters with the days' sailing and the fare for his whole
 *  party. A Docks that is no seaport says why. "Take ship" asks once more before the fare moves;
 *  on boarding the journey UI takes over exactly as a land journey's set-out hands it over. */
export function openTakeShip(api: BackendAPI, ui: UIOverlay): void {
  panel ??= new TownServicePanel(ui.root);
  shipArmed = '';
  panel.open('Take ship', async () => {
    const s = await passageOptions(api);
    if (!s.ok) {
      const why = s.message || 'No ship takes passengers from here.';
      // A Docks that is no seaport: say plainly that no ship takes passengers, and why.
      const text = s.reason === 'not_a_port'
        ? `No ship takes passengers from here: ${why.charAt(0).toLowerCase()}${why.slice(1)}`
        : why;
      return { head: s.port?.name ? `The docks of ${s.port.name}` : undefined, rows: [], empty: text };
    }
    const heads = s.party?.size ?? 1;
    if (shipArmed && !s.destinations.some((d) => d.id === shipArmed && d.can_afford)) shipArmed = '';
    const rows: ServiceRow[] = s.destinations.map((d) => {
      const armed = shipArmed === d.id;
      return {
        title: d.name,
        note: d.can_afford ? sailing(d.days) : `${sailing(d.days)} · more than your purse holds`,
        price: fmtLSD(d.fare),
        button: {
          text: armed ? 'Pay and board' : 'Take ship',
          disabled: !d.can_afford,
          run: async () => {
            if (!armed) {
              shipArmed = d.id;
              return `The fare to ${d.name} is ${fmtLSD(d.fare)} for ${heads === 1 ? 'you alone' : `your party of ${heads}`}. Press "Pay and board" to sail.`;
            }
            shipArmed = '';
            let r: PassageEmbarkResult;
            try {
              r = await passageEmbark(api, d.id, s.structure_id ?? undefined);
            } catch (err) {
              return refusalText(err) || 'The ship will not take you.';
            }
            const j = r.journey;
            departScene(r, { ui }); // the talk the boarding ended, closed before the map (P3.8)
            const waits = (j.sails_in_minutes ?? 0) > 0 ? ' She sails at first light.' : '';
            ui.pushEvent(
              `(You pay ${r.paid_to_name || 'the dockmaster'} ${fmtLSD(r.fare)} and take ship for ${j.to_name} — ` +
                `${j.party_size} soul${j.party_size === 1 ? '' : 's'}, ${sailing(j.days)}.${waits})`,
            );
            // The hand-over a land journey's set-out makes (MusterPanel.setOut, HUDBar): the
            // pending-trip and journey listeners refresh, and the map takes the voyage.
            window.dispatchEvent(new CustomEvent('sovereign:pending-trip'));
            window.dispatchEvent(new CustomEvent('sovereign:journey'));
            closeTownServices();
            void window.__sovereign?.goto('overworld');
            return null;
          },
        },
      };
    });
    return {
      head: `${s.port?.name ?? 'The docks'} · ${heads === 1 ? 'you alone' : `a party of ${heads}`} · your purse ${fmtLSD(s.gold ?? 0)}`,
      rows,
      empty: 'No other port lies on these waters.',
      // Q6: the server does not mask this name, so a stranger dockmaster is never named here.
      foot: `${fmtLSD(s.fare_per_head_day)} a head for each day at sea${s.master
        ? `, paid to ${s.master.known === true && s.master.name ? s.master.name : 'the dockmaster'}` : ''}.`,
    };
  }, coinChanged);
}

/** THE BARBER (bugs/triaged/20261120-220110-i-would-like-to-be-able-to-change-my-hai): inside a
 *  Barber-Surgeon's shop with the barber there and awake, the lord's hair is cut to any SHORTER
 *  length for a penny (it grows back a step every few months, up to its old length). The server
 *  gates on his live room, the barber's presence and the hour; in a talk it is done only with the
 *  barber in it. A new length is a new body: the wardrobe's "Dressing…" cue watches the re-bake. */
export function openBarber(api: BackendAPI, ui: UIOverlay): void {
  panel ??= new TownServicePanel(ui.root);
  panel.open('The barber', async () => {
    const s = await barberState(api);
    if (!s.here) return { rows: [], empty: s.reason || 'There is no barber here.' };
    const rows: ServiceRow[] = (s.cuts ?? []).map((c) => ({
      title: `Cut ${c.words}`,
      price: fmtLSD(s.price ?? 0),
      button: {
        text: 'Cut',
        disabled: !s.open || (s.purse ?? 0) < (s.price ?? 0),
        run: async () => {
          const r = await barberCut(api, c.length);
          if (!r.ok) return r.reason ?? 'The barber will not cut it.';
          if (r.date && r.time) ui.setClock(r.date, r.time);
          ui.pushEvent(`(The barber cuts your hair ${c.words} — ${fmtLSD(r.paid ?? 0)}.)`);
          // (on-foot P3.10, G#31) what passed while the clock moved (the reply's `events`), told as every surface tells them
          for (const e of r.events ?? []) ui.pushEvent(e);
          watchDressing(api);
          window.dispatchEvent(new Event('sovereign:tick'));
          return 'It is done.';
        },
      },
    }));
    return {
      head: `Your hair is ${s.length_words ?? ''} · your purse ${fmtLSD(s.purse ?? 0)}`,
      rows,
      empty: s.locked || 'It is already as short as a barber can cut it.',
      foot: s.open ? 'It grows back, a little every few months.' : (s.reason ?? ''),
    };
  }, coinChanged);
}

const WORK_STAGES = ['groundwork', 'foundations', 'walls rising', 'roof & timber'];
const WORK_STALLS: Record<string, string> = {
  unpaid: 'stalled — unpaid instalment', materials: 'stalled — awaiting materials', no_worker: 'stalled — no hands on site',
};
const CREW_STATUS: Record<string, string> = {
  working: 'at work', off_shift: 'off shift', injured: 'injured', sick: 'abed', gaoled: 'gaoled', dead: 'dead',
};

/** On-site construction inspection, crew status, injury choice, and abandoned-work salvage/resume. */
export function openSiteInspection(api: BackendAPI, ui: UIOverlay, opts: { siteId?: string; countyId?: string; title?: string }): void {
  panel ??= new TownServicePanel(ui.root);
  panel.open(opts.title || 'Construction Works', async () => {
    const s = await fetchSiteState(api, opts);
    if (!s.ok) return { rows: [], empty: s.reason || 'No construction work stands here.' };
    const abandoned = s.abandoned ?? [];
    if (!s.active && !abandoned.length) return { rows: [], empty: s.reason || 'No active or abandoned work here.' };
    const siteId = s.site_id || opts.siteId;
    const countyId = s.county_id || opts.countyId;
    const rows: ServiceRow[] = [];
    let head = `${opts.title || 'Abandoned works'} · ${abandoned.length} unfinished work${abandoned.length === 1 ? '' : 's'}`;
    const tick = () => window.dispatchEvent(new Event('sovereign:tick'));
    if (s.active) {
      const stage = WORK_STAGES[Math.max(0, Math.min(3, s.build_stage ?? 0))] ?? 'under way';
      const flags = [s.frost_slow ? 'frost slowdown (½ pace)' : '', s.stall_reason ? (WORK_STALLS[s.stall_reason] ?? `stalled (${s.stall_reason})`) : ''].filter(Boolean);
      head = [s.work_name || 'Active works', `${s.weeks_done ?? 0} / ${s.weeks ?? 0} weeks (${stage})`, ...flags].join(' · ');
      rows.push({
        title: 'Tally & materials',
        note: s.inspected_today ? 'already inspected today' : !s.present ? 'stand at the site in person to inspect'
          : !s.own_county ? "another lord's works" : (s.where_text || 'check stone loads, timber, and tallies'),
        button: {
          text: 'Inspect tally & materials', disabled: !s.can_inspect,
          run: async () => {
            const r = await inspectSiteWorks(api, { siteId, countyId });
            if (!r.ok) return r.reason || 'Cannot inspect the tally right now.';
            const msg = r.reason || (r.found ? 'Skimming caught; a case is entered on your roll.' : 'Tallies and stone loads match the book.');
            ui.pushEvent(`(${msg})`);
            tick();
            return msg;
          },
        },
      });
      if (s.injury && !s.injury.resolved) {
        const inj = s.injury;
        const handleInjury = (choice: 'care' | 'press') => async () => {
          const r = await resolveSiteInjury(api, { siteId, countyId, choice });
          if (!r.ok) return r.reason === 'short_coin' ? 'Not enough coin for care (12d).' : (r.reason || 'Cannot settle this order.');
          ui.pushEvent(choice === 'care'
            ? `(You pay ${fmtLSD(r.paid_d ?? 12)} for ${inj.name}'s care and rest.)`
            : `(You bid the crew press on without paying for ${inj.name}'s care.)`);
          tick();
          return choice === 'care' ? 'Care paid (12d); the crew takes note.' : 'The works press on.';
        };
        rows.push(
          { title: `Injured hand: ${inj.name} (${inj.role})`, note: 'Pay for rest and tending', price: fmtLSD(12), button: { text: 'Pay care (12d)', disabled: !s.own_county, run: handleInjury('care') } },
          { title: `Withhold care for ${inj.name}`, note: 'Keep the yard moving without payment', button: { text: 'Press on', disabled: !s.own_county, run: handleInjury('press') } },
        );
      }
      const living = (s.crew ?? []).filter((c) => c.status !== 'dead');
      if (living.length) living.forEach((c) => rows.push({ title: `${c.name} · ${c.role} · ${CREW_STATUS[c.status] ?? c.status}` }));
      else rows.push({ title: 'Crew', note: 'No living hands presently assigned.' });
    }
    if (countyId) {
      abandoned.forEach((ab, idx) => {
        const label = ab.name || ab.key.replace(/^ind:/, '').replace(/_/g, ' ');
        const prog = `${ab.weeks_done ?? 0} / ${ab.weeks ?? 0} weeks (stage ${ab.stage ?? ab.build_stage ?? 1})`;
        rows.push(
          {
            title: `Abandoned: ${label}`, note: prog,
            button: {
              text: 'Resume work', disabled: !s.own_county || s.active,
              run: async () => {
                const r = await actAbandonedSite(api, { countyId, index: idx, action: 'resume' });
                if (!r.ok) return r.reason || r.message || 'Cannot resume this work.';
                ui.pushEvent(`(Work resumes on ${label}.)`);
                tick();
                return 'Work resumed.';
              },
            },
          },
          {
            title: `Salvage ${label} yard`, note: 'Recover 40% of delivered stone and timber to county stock',
            button: {
              text: 'Salvage materials (40%)', disabled: !s.own_county,
              run: async () => {
                const r = await actAbandonedSite(api, { countyId, index: idx, action: 'salvage' });
                if (!r.ok) return r.reason || r.message || 'Cannot salvage this yard.';
                const got = Object.entries(r.returned ?? {}).map(([k, v]) => `${v} ${k.replace(/_/g, ' ')}`).join(', ');
                ui.pushEvent(`(The abandoned ${label} yard is cleared${got ? ` — recovered ${got}` : ''}.)`);
                tick();
                return got ? `Salvaged: ${got}.` : 'Yard cleared.';
              },
            },
          },
        );
      });
    }
    return {
      head, rows,
      foot: s.active ? (s.can_inspect ? 'Inspect tallies once a day on site.' : (s.inspected_today ? 'Inspected today.' : '')) : 'Resume unfinished work or salvage 40% of its materials.',
    };
  }, coinChanged);
}

const emitTick = (): void => { window.dispatchEvent(new Event('sovereign:tick')); };
const todayOrd = (): number => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(worldDateKey() ?? '');
  return m ? Math.floor(Date.UTC(+m[1], +m[2] - 1, +m[3]) / 86_400_000) + 719163 : 0;
};
const act = <T extends { ok: boolean; reason?: string }>(
  ui: UIOverlay, call: () => Promise<T>, fail: string, ok: (r: T) => [string, string],
): (() => Promise<string>) => async () => {
  const r = await call();
  if (!r.ok) return r.reason || fail;
  const [ev, note] = ok(r);
  ui.pushEvent(`(${ev})`);
  emitTick();
  return note;
};

/** Pilgrimage vows, veneration & relic theft (Epic 2). */
export function openPilgrimagePanel(api: BackendAPI, ui: UIOverlay, siteId?: string, roomId?: string): void {
  panel ??= new TownServicePanel(ui.root);
  let vowKind: 'devotional' | 'penitential' = 'devotional', vowStyle: 'humble' | 'retinue' = 'humble';
  let almsD = 0, seekAbs = false, abandonArm = false, stealArm = false;
  panel.open('Pilgrimage', async () => {
    let s = await pilgrimageState(api, siteId);
    if (siteId && s.active_vow && !s.at_vow_site && s.active_vow.site_loc_id !== siteId) s = await pilgrimageState(api);
    if (!s.ok) return { rows: [], empty: s.reason || 'Pilgrimage records are unavailable.' };
    const v = s.active_vow, target = s.site_id || v?.site_loc_id || siteId || '', rows: ServiceRow[] = [];
    if (v) {
      const left = Math.max(0, v.due_day - (todayOrd() || v.sworn_day)), due = dateText(v.due_day);
      rows.push({
        title: `Active vow: ${v.site_name}`,
        note: `${v.kind} (${v.style}) · ${v.relic || 'holy shrine'} · ${left} day${left === 1 ? '' : 's'} left${due ? ` (due ${due})` : ''}`,
        button: {
          text: abandonArm ? 'Confirm abandon' : 'Abandon vow',
          run: async () => {
            if (!abandonArm) { abandonArm = true; return 'Breaking a vow costs piety and stains your name. Press "Confirm abandon" to break it.'; }
            abandonArm = false;
            return act(ui, () => pilgrimageAbandon(api), 'Could not abandon the vow.', () => [`You abandon your pilgrimage vow to ${v.site_name}.`, 'Pilgrimage vow abandoned.'])();
          },
        },
      });
    }
    if (s.at_vow_site && target) {
      const wantAbs = seekAbs || v?.kind === 'penitential';
      rows.push(
        { title: 'Shrine alms', note: almsD ? `offer ${fmtLSD(almsD)} at the shrine` : 'optional — none offered', price: almsD ? fmtLSD(almsD) : 'None', button: { text: 'Change alms', run: async () => { almsD = almsD === 0 ? 12 : almsD === 12 ? 60 : almsD === 60 ? 240 : 0; return null; } } },
        { title: 'Seek absolution', note: wantAbs ? 'remission of grave sins on completion' : 'devotional veneration only', button: { text: wantAbs ? 'Absolution: On' : 'Absolution: Off', disabled: v?.kind === 'penitential', run: async () => { seekAbs = !seekAbs; return null; } } },
        {
          title: `Venerate ${v?.relic || 'relic'} & complete`, note: `complete pilgrimage at ${v?.site_name || 'this shrine'}`, price: almsD ? fmtLSD(almsD) : undefined,
          button: {
            text: 'Venerate Relic & Complete',
            run: act(ui, () => pilgrimageComplete(api, target, almsD, wantAbs), 'The pilgrimage cannot be completed here.', (r) => {
              abandonArm = false; stealArm = false;
              const abs = r.absolved_count ? `; ${r.absolved_count} grave sin${r.absolved_count === 1 ? '' : 's'} absolved` : '';
              return [`You venerate the relic and fulfill your pilgrimage${r.piety_delta ? ` (+${r.piety_delta} piety)` : ''}${abs}.`, 'Pilgrimage fulfilled.'];
            }),
          },
        },
      );
    }
    if (!v && (s.available_sites ?? []).length) {
      rows.push(
        { title: `Vow kind: ${vowKind === 'devotional' ? 'Devotional' : 'Penitential'}`, note: vowKind === 'penitential' ? 'seeks absolution of grave sins' : 'devotion and pilgrim grace', button: { text: vowKind === 'devotional' ? 'Penitential' : 'Devotional', run: async () => { vowKind = vowKind === 'devotional' ? 'penitential' : 'devotional'; return null; } } },
        { title: `Style: ${vowStyle === 'humble' ? 'Humble' : 'Retinue'}`, note: vowStyle === 'humble' ? 'humble road (+piety bonus)' : 'lordly travel with retinue', button: { text: vowStyle === 'humble' ? 'Retinue' : 'Humble', run: async () => { vowStyle = vowStyle === 'humble' ? 'retinue' : 'humble'; return null; } } },
        ...s.available_sites.map((site) => ({
          title: `${site.name}${site.rank ? ` (${site.rank})` : ''}`, note: site.relic || site.faith || 'holy shrine',
          button: { text: 'Swear vow', run: act(ui, () => pilgrimageSwear(api, site.site_id, vowKind, vowStyle), 'Could not swear that vow.', () => [`You swear a ${vowKind} pilgrimage vow (${vowStyle}) to ${site.name}.`, `Vow sworn to ${site.name}.`]) },
        })),
      );
    }
    if (s.relic_present && target) {
      rows.push({
        title: 'Steal Relic ⚠',
        note: !roomId ? 'Stand beside the shrine to reach the relic.' : stealArm ? 'SACRILEGE — severe sin & church crime if caught or known!' : 'Sacrilege warning: taking a shrine relic is theft and grave sin',
        button: {
          text: stealArm ? 'Confirm Steal Relic' : 'Steal Relic', disabled: !roomId,
          run: async () => {
            if (!stealArm) { stealArm = true; return 'Sacrilege warning: stealing a holy relic is a grave sin and crime. Press "Confirm Steal Relic" to seize it.'; }
            stealArm = false;
            return act(ui, () => pilgrimageStealRelic(api, target, roomId!), 'The relic could not be taken.', (r) => [`You seize the shrine's holy relic${r.seen ? ' — eyes witnessed your sacrilege!' : ' in silence.'}`, r.seen ? 'Relic stolen — you were seen!' : 'Relic stolen.'])();
          },
        },
      });
    }
    const done = s.completed_count ? `${s.completed_count} pilgrimage${s.completed_count === 1 ? '' : 's'} completed` : 'Pilgrimage vows';
    return { head: `${done}${s.has_badge ? ' · pilgrim badge worn' : ''}`, rows, empty: 'No holy sites of your faith are open to a pilgrimage vow.', foot: v ? 'Fulfill your vow at the shrine before it falls overdue.' : 'Swear a vow to a holy site of your faith.' };
  }, coinChanged);
}

/** Monastery Scriptorium, Library, Hospitality & Send Kin to Vows (Epic 2). */
export function openMonasteryServices(api: BackendAPI, ui: UIOverlay, sid: string): void {
  panel ??= new TownServicePanel(ui.root);
  let hospAlms = 0, vowArm = '', abdicateArm = false;
  panel.open('Monastery Services', async () => {
    const s = await monasteryState(api, sid);
    if (!s.ok) return { rows: [], empty: s.reason || 'This house offers no services right now.' };
    const rows: ServiceRow[] = [
      { title: '— Scriptorium —', note: 'Commission or cancel a manuscript copy' },
      ...(s.active_orders ?? []).map((o) => {
        const pct = o.progress > 0 && o.progress <= 1 ? Math.round(o.progress * 100) : Math.round(o.progress ?? 0);
        return { title: `Order: ${o.label}`, note: `${o.status} · ${pct}%`, button: { text: 'Cancel copy', run: act(ui, () => monasteryCancelCopy(api, sid, o.id), 'Could not cancel the copy.', (r) => [`Your copy of ${o.label} is cancelled${r.refunded ? ` — ${fmtLSD(r.refunded)} refunded` : ''}.`, 'Order cancelled.']) } };
      }),
      ...(s.scriptorium_books ?? []).map((b) => ({
        title: b.label, note: `${b.days} day${b.days === 1 ? '' : 's'} to copy`, price: fmtLSD(b.price_d),
        button: { text: 'Order copy', run: act(ui, () => monasteryOrderCopy(api, sid, b.key), 'The scriptorium cannot take that order.', (r) => [`You commission a copy of ${b.label} for ${fmtLSD(r.paid ?? b.price_d)}.`, `Ordered ${b.label}.`]) },
      })),
      { title: '— Library —', note: 'Study volumes held by the house' },
      ...((s.library_books ?? []).length
        ? s.library_books.map((b) => ({
            title: b.label, note: b.read ? 'read through' : 'available to study',
            button: b.read ? undefined : { text: 'Study', run: act(ui, () => monasteryStudy(api, sid, b.key), 'You cannot study that volume now.', (r) => [`You study ${b.label} in the monastery library${r.finished ? ' and finish the volume' : ''}.`, r.finished ? `Finished ${b.label}.` : `Studied ${b.label}.`]) },
          }))
        : [{ title: 'No volumes available' }]),
      { title: '— Hospitality —', note: 'Dormitory rest and refectory meal' },
      { title: 'Voluntary alms', note: hospAlms ? `offer ${fmtLSD(hospAlms)} for the house` : 'none — hospitality is freely given', price: hospAlms ? fmtLSD(hospAlms) : 'Free', button: { text: 'Change alms', run: async () => { hospAlms = hospAlms === 0 ? 6 : hospAlms === 6 ? 12 : hospAlms === 12 ? 60 : 0; return null; } } },
      { title: 'Rest & refectory meal', note: s.can_hospitality ? 'take shelter, meal and ease' : 'not available right now', price: hospAlms ? fmtLSD(hospAlms) : undefined, button: { text: 'Rest & Meal', disabled: !s.can_hospitality, run: act(ui, () => monasteryHospitality(api, sid, hospAlms), 'Hospitality is not offered right now.', (r) => [`You take rest and a meal at ${s.name || 'the monastery'}${r.alms_paid ? `, leaving ${fmtLSD(r.alms_paid)} in alms` : ''}.`, 'Rest and meal taken.']) } },
      { title: '— Religious Vows —', note: 'Urge eligible kin to profess vows (consent & chapel rite)' },
      ...((s.eligible_kin ?? []).length
        ? s.eligible_kin.map((k) => ({
            title: k.name, note: [k.relation, k.role].filter(Boolean).join(' · '),
            button: {
              text: vowArm === k.cid ? 'Confirm proposal' : 'Urge vows',
              run: async () => {
                if (vowArm !== k.cid) { vowArm = k.cid; return `Press "Confirm proposal" to urge ${k.name} to profess religious vows.`; }
                vowArm = '';
                return act(ui, () => monasteryVows(api, sid, k.cid), 'That kinsman cannot take vows here.', (r) => {
                  const ext = r as { accepted?: boolean; refused?: boolean; reason?: string; rite_day?: number; line?: string; role?: string };
                  if (ext.accepted === false || ext.refused) return [`${k.name} refuses vows${ext.reason ? ` (${ext.reason})` : ''}.`, `${k.name} refused vows.`];
                  return [ext.line || (ext.rite_day ? `${k.name} consents: a vows rite is set at ${s.name || 'the monastery'}.` : `${k.name} takes monastic vows${ext.role ? ` as ${ext.role}` : ''} at ${s.name || 'the monastery'}.`), ext.rite_day ? 'Vows rite scheduled.' : `${k.name} committed to vows.`];
                })();
              },
            },
          }))
        : [{ title: 'No eligible kin', note: 'Unmarried, unlanded close kin of this faith' }]),
      {
        title: 'Take vows & abdicate',
        note: abdicateArm ? 'WARNING: Permanent — abdicate ALL titles to your heir and enter vows' : 'Renounce your titles to your heir and retire into this house',
        button: {
          text: abdicateArm ? 'Confirm abdication' : 'Take vows…',
          run: async () => {
            if (!abdicateArm) { abdicateArm = true; return 'WARNING: Permanent abdication passes your seat to your heir. Press "Confirm abdication" to swear vows.'; }
            abdicateArm = false;
            return act(ui, () => fetch(`${api.base}/api/vows/abdicate`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ house_id: sid }) }).then((r) => r.json()), 'You cannot abdicate to vows right now.',
              (r) => { const e = r as { line?: string; heir_name?: string }; return [e.line || `You abdicate and profess vows at ${s.name || 'the monastery'}${e.heir_name ? `; ${e.heir_name} succeeds you` : ''}.`, 'Vows professed; seat passed to heir.']; })();
          },
        },
      },
    ];
    return { head: `${s.name || 'Monastery'}${s.faith ? ` · ${s.faith}` : ''}`, rows, foot: 'Scriptorium orders complete as monks work.' };
  }, coinChanged);
}

/** Hermitage spiritual acts: Counsel, Confession, Blessing & Alms (Epic 2). */
export function openHermitagePanel(api: BackendAPI, ui: UIOverlay, sid: string): void {
  panel ??= new TownServicePanel(ui.root);
  let almsD = 12, sinIdx = 0;
  panel.open('Hermitage', async () => {
    const s = await hermitageState(api, sid);
    if (!s.ok) return { rows: [], empty: s.reason || 'This cell answers no call.' };
    let sins: { deed_id: string; label: string; severity: number; secret: boolean }[] = [];
    try { const sd = await fetch(`${api.base}/api/confession/sins?priest_id=${encodeURIComponent(s.hermit_cid || '')}`).then((r) => r.json()); if (Array.isArray(sd?.sins)) sins = sd.sins; } catch { /* fallback */ }
    if (sinIdx >= sins.length) sinIdx = 0;
    const picked = sins[sinIdx] ?? null, acts = new Set(s.acts ?? ['counsel', 'confession', 'blessing', 'alms']);
    const run = (key: string, verb: string, amt?: number, deedId?: string) => act(ui, () => deedId
      ? fetch(`${api.base}/api/hermitage/act`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sid, act: key, alms_d: amt ?? 0, deed_id: deedId }) }).then((r) => r.json())
      : hermitageAct(api, sid, key, amt), 'Nothing comes of it.', (r) => {
      const extra = r.absolved_deed_id ? ' A sin is absolved in penance.' : r.note ? ` — ${r.note}.` : '';
      return [`${verb} at ${s.name || 'the hermitage'}${r.alms_paid ? ` — ${fmtLSD(r.alms_paid)}` : ''}.${extra}`, r.absolved_deed_id ? 'Confession heard; a sin is absolved.' : (r.note || `${verb}.`)];
    });
    const rows: ServiceRow[] = [
      ...(s.vacant ? [{ title: 'Vacant quiet cell', note: 'No hermit dwells here; quiet prayer and alms remain.' }] : []),
      { title: 'Seek Counsel', note: s.vacant ? 'requires a living hermit' : 'ease your spirit with pious counsel', button: { text: 'Seek Counsel', disabled: s.vacant || !acts.has('counsel'), run: run('counsel', 'You seek counsel') } },
      ...(sins.length > 1 ? [{ title: `Sin to confess (${sinIdx + 1}/${sins.length})`, note: `${picked.label} · Sev ${picked.severity}/10 · ${picked.secret ? 'Secret' : 'Public'}`, button: { text: 'Next sin', run: async () => { sinIdx = (sinIdx + 1) % sins.length; return null; } } }] : []),
      { title: 'Confession', note: s.vacant ? 'requires a living hermit' : (picked ? `confess "${picked.label}" (Sev ${picked.severity}/10)` : 'confess a church sin for penance'), button: { text: 'Confession', disabled: s.vacant || !acts.has('confession'), run: run('confession', picked ? `You confess ${picked.label}` : 'You make confession', undefined, picked?.deed_id) } },
      { title: 'Ask Blessing', note: s.vacant ? 'quiet prayer at the vacant shrine' : `ask ${s.hermit_name || 'the hermit'}'s blessing`, button: { text: 'Ask Blessing', disabled: !acts.has('blessing'), run: run('blessing', s.vacant ? 'You pray at the vacant cell' : 'You receive a blessing') } },
      { title: 'Alms offering', note: `leave ${fmtLSD(almsD)} at the hermitage`, price: fmtLSD(almsD), button: { text: 'Change amount', run: async () => { almsD = almsD === 1 ? 12 : almsD === 12 ? 60 : almsD === 60 ? 240 : 1; return null; } } },
      { title: 'Leave Alms', note: 'offer alms for piety and quiet', price: fmtLSD(almsD), button: { text: 'Leave Alms', disabled: !acts.has('alms'), run: run('alms', 'You leave alms', almsD) } },
    ];
    return { head: `${s.name || 'Hermitage'} · ${s.vacant ? 'vacant quiet cell' : (s.hermit_name || 'the hermit')}`, rows, foot: s.vacant ? 'A quiet shrine in the wilds.' : 'The hermit keeps solitude here.' };
  }, coinChanged);
}

/** Vacant marginal POI claim & lordly franchise keeper appointment (Epic 2). */
export function openFranchisePanel(api: BackendAPI, ui: UIOverlay, sid: string, countyId?: string): void {
  panel ??= new TownServicePanel(ui.root);
  let waive = false;
  panel.open('Keeper & Franchise', async () => {
    const s = await franchiseState(api, sid, countyId);
    if (!s.ok) return { rows: [], empty: s.reason || 'No franchise record stands here.' };
    const rows: ServiceRow[] = [{
      title: s.vacant ? 'Status: Vacant' : `Keeper: ${s.keeper_name || 'Inhabited'}`,
      note: s.tier === 1 ? `Lordly franchise · entry fine ${fmtLSD(s.entry_fine_d)}` : s.tier === 3 ? 'Marginal wilderness shelter' : 'Local workplace',
    }];
    if (s.can_claim) {
      rows.push({ title: 'Claim vacant site', note: 'Take possession of this vacant wilderness shelter', button: { text: 'Claim site', run: act(ui, () => franchiseClaim(api, sid), 'You cannot claim this site.', () => [`You claim the vacant ${s.kind || 'site'}.`, 'Site claimed.']) } });
    }
    if (s.vacant && s.own_county) {
      if (s.entry_fine_d > 0) rows.push({ title: `Entry fine: ${waive ? 'Waived (0d)' : fmtLSD(s.entry_fine_d)}`, note: waive ? 'appoint without taking an entry fine' : 'collect customary entry fine on grant', button: { text: waive ? 'Require fine' : 'Waive fine', run: async () => { waive = !waive; return null; } } });
      for (const c of s.candidates ?? []) {
        rows.push({
          title: c.name, note: c.relation || 'local candidate', price: waive ? 'Waived' : fmtLSD(c.fine_d),
          button: { text: waive ? 'Appoint (waive)' : 'Appoint keeper', run: act(ui, () => franchiseAppoint(api, sid, c.cid, waive), 'Could not appoint this keeper.', (r) => [`You appoint ${c.name} to keep the ${s.kind || 'site'}${waive ? ' (entry fine waived)' : ` for ${fmtLSD(r.paid ?? c.fine_d)}`}.`, `${c.name} appointed.`]) },
        });
      }
      if (!(s.candidates ?? []).length && !s.can_claim) rows.push({ title: 'No candidates available', note: 'No eligible living local is ready to take this post.' });
    }
    return { head: `${s.kind || 'Site'} (Tier ${s.tier}) · ${s.vacant ? 'vacant' : (s.keeper_name || 'kept')}${s.own_county ? ' · your county' : ''}`, rows, foot: s.own_county ? 'Tier 1 franchises are granted by the county lord.' : 'Only the county lord may appoint a franchise keeper.' };
  }, coinChanged);
}

/** Bandit Hideout & Smuggler's Cove camp actions: Raid, Parley & Black-Market Fence (Epic 3). */
export function openOutlawSitePanel(api: BackendAPI, ui: UIOverlay, sid: string): void {
  panel ??= new TownServicePanel(ui.root);
  let parleyD = 60;
  panel.open('Outlaw Camp', async () => {
    const [s, inv] = await Promise.all([outlawState(api, sid), api.inventory('player').catch(() => null)]);
    if (!s.ok) return { rows: [], empty: s.reason || 'Nothing stirs at this hideout.' };
    const crew = s.crew ?? [], stash = s.stash ?? [];
    const rows: ServiceRow[] = [
      { title: s.cleared ? 'Status: Cleared' : `Crew present (${crew.length})`, note: s.present ? (s.cleared ? 'The camp has been broken and stands empty.' : 'Living outlaws hold this ground.') : 'Stand on site to confront or deal with them.' },
      ...crew.map((c) => ({ title: c.name, note: c.role || 'outlaw' })),
    ];
    if (!s.cleared) {
      rows.push({
        title: 'Raid & Clear', note: s.can_raid ? 'Disperse the outlaw band and clear this camp' : 'Not possible right now',
        button: { text: 'Raid & Clear', disabled: !s.present || !s.can_raid, run: act(ui, () => outlawRaid(api, sid), 'The raid fails.', (r) => { const capN = Array.isArray(r.captured) ? r.captured.length : (r.captured ?? 0); const parts = [capN ? `${capN} captured` : '', r.dispersed ? `${r.dispersed} dispersed` : ''].filter(Boolean).join(', '); return [`You raid and clear the ${s.kind || 'outlaw camp'}${parts ? ` (${parts})` : ''}.`, 'Camp raided and cleared.']; }) },
      });
    }
    if (!s.cleared && s.can_parley) {
      rows.push(
        { title: `Parley purse: ${fmtLSD(parleyD)}`, note: 'Coin offered to bribe or demanded as cut', price: fmtLSD(parleyD), button: { text: 'Change sum', run: async () => { parleyD = parleyD === 24 ? 60 : parleyD === 60 ? 120 : parleyD === 120 ? 240 : 24; return null; } } },
        { title: 'Parley — Bribe', note: 'Pay for truce and safe passage', price: fmtLSD(parleyD), button: { text: 'Bribe', disabled: !s.present, run: act(ui, () => outlawParley(api, sid, 'bribe', parleyD), 'They refuse your coin.', (r) => [`You pay ${fmtLSD(r.paid ?? parleyD)} to buy truce at the ${s.kind || 'camp'}.`, 'Bribe accepted.']) } },
        { title: 'Parley — Extort', note: 'Demand a cut of their takings', price: fmtLSD(parleyD), button: { text: 'Extort', disabled: !s.present, run: act(ui, () => outlawParley(api, sid, 'extort', parleyD), 'They will not pay.', (r) => [`You extort ${fmtLSD(r.collected ?? r.pence ?? parleyD)} from the ${s.kind || 'outlaws'}.`, 'Cut collected.']) } },
      );
    }
    if (s.present && s.can_fence) {
      const sellable = (inv?.items ?? []).filter((it) => !it.letter_meta && !it.worn && (it.value ?? 0) > 0).slice(0, 8);
      rows.push({ title: '— Black-Market Fence —', note: 'Buy stashed contraband or sell carried goods' });
      for (const it of stash) {
        rows.push({ title: it.name, note: 'Stashed contraband', price: fmtLSD(it.price_d), button: { text: 'Buy', run: act(ui, () => outlawFence(api, sid, 'buy', it.id, it.price_d), 'The fence will not sell that.', (r) => [`You buy ${it.name} from the fence for ${fmtLSD(r.paid ?? it.price_d)}.`, `Bought ${it.name}.`]) } });
      }
      for (const it of sellable) {
        const ask = Math.max(1, Math.round(it.value * 0.6));
        rows.push({ title: `Sell: ${it.name}`, note: 'Fence offer (no questions asked)', price: fmtLSD(ask), button: { text: 'Sell', run: act(ui, () => outlawFence(api, sid, 'sell', it.id, ask), 'The fence refuses that item.', (r) => [`You fence ${it.name} for ${fmtLSD(r.paid ?? r.pence ?? ask)}.`, `Sold ${it.name}.`]) } });
      }
      if (!stash.length && !sellable.length) rows.push({ title: 'Nothing to trade', note: 'No stashed contraband or sellable carried goods.' });
    }
    return { head: `${s.kind || 'Outlaw Camp'} · ${s.cleared ? 'Cleared' : `${crew.length} crew`}`, rows, foot: s.present ? 'Dealings with outlaws carry legal and moral risk.' : 'Approach the camp to act.' };
  }, coinChanged);
}

/** Lighthouse beacon upkeep, Log Desk sightings & Great Lamp douse (Epic 3). */
export function openLighthousePanel(api: BackendAPI, ui: UIOverlay, sid: string): void {
  panel ??= new TownServicePanel(ui.root);
  let douseArm = false, orderKeeper = false, coveNotice = '';
  let latestLog: LighthouseLogEntry[] | null = null;
  panel.open('Lighthouse Watch', async () => {
    const s = await lighthouseState(api, sid);
    if (!s.ok) return { rows: [], empty: s.reason || 'The lantern room answers no call.' };
    const entries = latestLog ?? s.log_entries ?? [];
    const rows: ServiceRow[] = [
      { title: `Great Lamp: ${s.lit ? 'Lit' : 'Dark'}`, note: `${s.staffed ? 'Staffed' : 'Unstaffed'} · ${s.fuel_days} day${s.fuel_days === 1 ? '' : 's'} fuel${s.doused_by ? ' · deliberately doused' : ''}` },
      {
        title: 'Supply Oil/Tallow (14d)', note: s.present ? 'Refuel the lamp (uses carried oil/candles or 28d)' : 'Stand at the lighthouse to supply it', price: fmtLSD(28),
        button: { text: 'Supply (14d)', disabled: !s.present, run: act(ui, () => lighthouseSupply(api, sid, 14), 'Could not supply the lamp.', (r) => { douseArm = false; const fuelItem = r.used_item_name || r.used_item; return [`You supply the Great Lamp${fuelItem ? ` with ${fuelItem}` : r.paid ? ` for ${fmtLSD(r.paid)}` : ''} (${r.fuel_days ?? s.fuel_days + 14}d fuel).`, 'Lamp supplied and lit.']; }) },
      },
      {
        title: 'Read Log Desk', note: 'Examine passing cogs, storm wrecks and unlit night-landings',
        button: {
          text: 'Read Log Desk', disabled: !s.present,
          run: act(ui, () => lighthouseReadLog(api, sid), 'The log desk cannot be read.', (r) => {
            if (r.log_entries ?? r.entries) latestLog = (r.log_entries ?? r.entries)!;
            const cov = r.revealed_cove ?? r.revealed;
            const cname = r.revealed_cove_name || (typeof cov === 'string' ? '' : (cov?.name || ''));
            coveNotice = cov || r.cove_revealed ? `Unlit night-landings point to a hidden cove${cname ? ` (${cname})` : ''} — now marked on your map!` : '';
            return [`You read the lighthouse log desk.${coveNotice ? ` ${coveNotice}` : ''}`, coveNotice || 'Log desk inspected.'];
          }),
        },
      },
      ...(coveNotice ? [{ title: 'Revealed Smuggler\'s Cove', note: coveNotice }] : []),
      ...(s.staffed && s.lit ? [{ title: `Douse method: ${orderKeeper ? 'Order keeper' : 'Douse yourself'}`, note: orderKeeper ? 'Ordering the keeper is always witnessed' : 'Unwitnessed if alone in the lantern', button: { text: orderKeeper ? 'Do yourself' : 'Order keeper', run: async () => { orderKeeper = !orderKeeper; douseArm = false; return null; } } }] : []),
      {
        title: 'Douse Great Lamp ⚠',
        note: douseArm ? 'WRECKING WARNING — darkening the beacon lures ships onto the rocks (grave crime & sin)!' : 'Warning: dousing the beacon endangers coastal shipping and risks a wrecking deed',
        button: {
          text: douseArm ? 'Confirm Douse' : 'Douse Great Lamp', disabled: !s.present || !s.lit,
          run: async () => {
            if (!douseArm) { douseArm = true; return 'Wrecking warning: extinguishing the Great Lamp endangers passing ships and stains your name if witnessed. Press "Confirm Douse" to extinguish it.'; }
            douseArm = false;
            return act(ui, () => lighthouseDouse(api, sid, orderKeeper), 'Could not douse the lamp.', (r) => [`You extinguish the Great Lamp${r.witnessed ? ' — witnessed!' : ' in darkness.'}`, r.witnessed ? 'Great Lamp doused (witnessed!).' : 'Great Lamp doused.'])();
          },
        },
      },
      { title: '— Watch Log —', note: entries.length ? `${entries.length} logged entr${entries.length === 1 ? 'y' : 'ies'}` : 'No sea entries recorded yet' },
      ...[...entries].reverse().slice(0, 10).map((e) => ({ title: e.text, note: [dateText(e.day) || (e.day ? `Day ${e.day}` : ''), e.kind].filter(Boolean).join(' · ') })),
    ];
    return { head: `Lighthouse · ${s.lit ? 'Lit' : 'Dark'} · ${s.fuel_days}d fuel · ${s.staffed ? 'staffed' : 'unstaffed'}`, rows, foot: s.lit ? 'A lit beacon halves storm-wreck risk along this coast.' : 'A dark tower leaves coastal shipping at the mercy of storms.' };
  }, coinChanged);
}

/** Coastal Shipwreck POI inspection: active wrecks, washed-up cargo, drowned master & wreckers (Epic 3). */
export function openShipwreckPanel(api: BackendAPI, ui: UIOverlay, poiId: string): void {
  panel ??= new TownServicePanel(ui.root);
  panel.open('Shipwreck & Salvage', async () => {
    const s = await shipwreckState(api, poiId);
    if (!s.ok) return { rows: [], empty: s.reason || 'Nothing lies washed ashore here.' };
    const wrecks = s.wrecks ?? [], cargo = s.cargo ?? [], rows: ServiceRow[] = [];
    if (s.corpse_name) rows.push({ title: `Drowned master: ${s.corpse_name}`, note: 'Body washed ashore beside the broken timbers' });
    if (s.wreckers_present) {
      const wid0 = wrecks.find((w) => w.wreckers_present)?.wid ?? wrecks[0]?.wid ?? '';
      rows.push({
        title: 'Shore wreckers on the beach!', note: 'Looters are stripping the hull and cargo',
        button: { text: 'Confront Shore Wreckers', disabled: !s.present, run: act(ui, () => shipwreckAct(api, poiId, wid0, 'catch_wreckers'), 'The wreckers slip away.', (r) => [r.note || r.message || 'You confront and arrest the shore wreckers.', 'Shore wreckers confronted.']) },
      });
    }
    for (const w of wrecks) {
      const goods = Object.entries(w.goods ?? {}).map(([k, v]) => `${v} ${k.replace(/_/g, ' ')}`).join(', ') || 'salvageable goods';
      const open = !/claimed|returned|closed/i.test(w.status);
      rows.push({
        title: `Wreck (${w.status || 'open'})`, note: `${goods}${w.day ? ` · ${dateText(w.day) || `Day ${w.day}`}` : ''}`,
        button: open ? { text: 'Claim Wreck', disabled: !s.present || !s.own_county, run: act(ui, () => shipwreckAct(api, poiId, w.wid, 'claim'), 'Cannot claim this wreck.', (r) => [`You claim the wreck's salvage${r.value_d ? ` (${fmtLSD(r.value_d)})` : ''}.`, 'Wreck claimed.']) } : undefined,
      });
      if (open) {
        rows.push({
          title: 'Return Wreck to Owner', note: 'Restore salvaged cargo to its rightful owner for honour and piety',
          button: { text: 'Return Wreck', disabled: !s.present || !s.own_county, run: act(ui, () => shipwreckAct(api, poiId, w.wid, 'return'), 'Cannot return this wreck.', (r) => [`You return the wreck's cargo to its owner${r.piety_delta ? ` (+${r.piety_delta} piety)` : ''}.`, 'Wreck returned to owner.']) },
        });
      }
    }
    if (cargo.length) {
      rows.push({ title: '— Washed-Up Cargo —', note: `${cargo.length} item${cargo.length === 1 ? '' : 's'} along the tideline` }, ...cargo.map((c) => ({ title: c.name, note: 'Washed ashore' })));
    }
    return { head: `Shipwreck · ${wrecks.length} wreck${wrecks.length === 1 ? '' : 's'}${s.own_county ? ' · your county' : ''}`, rows, empty: 'Only bleached ribs lie along the tideline.', foot: s.present ? 'Claim salvage by right of wreck, or return it to its owner.' : 'Walk onto the shore to act on this wreck.' };
  }, coinChanged);
}

const REQ_GOOD_LABELS: Record<string, string> = {
  iron_bar: 'Iron', ore_load: 'Ore', stone_load: 'Stone', timber_load: 'Timber',
  charcoal_load: 'Charcoal', salt_sack: 'Salt', wine_cask: 'Wine',
};

function isStashableItem(it: { id: string; worn?: boolean; bonus?: string; light?: unknown; letter_meta?: unknown; blob?: string }): boolean {
  if (it.worn || it.light || it.letter_meta || /^(key_|ltr_)/i.test(it.id)) return false;
  if (/^(key|chest|strongbox|tinderbox|light)$/i.test(String(it.bonus ?? '').trim())) return false;
  if (it.blob) {
    try {
      const b = JSON.parse(it.blob) as Record<string, unknown>;
      const kd = String(b.kind ?? '').trim().toLowerCase(), kept = String(b.kept ?? '').trim().toLowerCase();
      if (['key', 'keys', 'letter', 'chest', 'strongbox'].includes(kd)) return false;
      if (b.letter_meta || b.unsellable || b.starter_kit || b.placed || b.in_station || b.livery) return false;
      if (kept && kept !== 'carried' && kept !== 'worn') return false;
    } catch { /* ignore unparseable blob */ }
  }
  return true;
}

/** Wilderness site actions across extractive, frontier, barter & clandestine archetypes (Epic 4). */
export function openWildVerbsPanel(api: BackendAPI, ui: UIOverlay, sid: string, npcs: { cid: string; name: string }[] = []): void {
  panel ??= new TownServicePanel(ui.root);
  let reqGood = '', bribeD = 24, compIdx = -1, salvageArm = false;
  let sightings: string[] = [];
  panel.open('Site Actions', async () => {
    const s = await wildVerbsState(api, sid);
    if (!s.ok || s.archetype === 'none') return { rows: [], empty: s.reason || 'No special site actions stand here.' };
    const inv = s.archetype === 'clandestine' && s.present ? await api.inventory('player').catch(() => null) : null;
    const acts = new Set(s.actions ?? []), w = s.weather_status, rows: ServiceRow[] = [];
    const comp = compIdx >= 0 && compIdx < npcs.length ? npcs[compIdx] : null;
    if (s.archetype === 'extractive') {
      if (s.carter_note) rows.push({ title: 'County carter', note: s.carter_note });
      const avail = (s.requisition_goods ?? []).filter((g) => Boolean(g));
      const goodsList = avail.length ? avail : [
        /vineyard/i.test(s.kind) ? 'wine_cask' : /salt/i.test(s.kind) ? 'salt_sack' : /quarry/i.test(s.kind) ? 'stone_load'
          : /charcoal/i.test(s.kind) ? 'charcoal_load' : /logging/i.test(s.kind) ? 'timber_load' : 'iron_bar',
      ];
      if (!reqGood || !goodsList.includes(reqGood)) reqGood = goodsList[0];
      const curLabel = REQ_GOOD_LABELS[reqGood] ?? reqGood.replace(/_/g, ' ');
      rows.push({
        title: 'Inspect tallies & graft',
        note: !s.present ? 'Stand on site to audit tallies' : !s.own_county ? "Another lord's works" : 'Audit loads and tallies for skimming (once a day)',
        button: { text: 'Inspect tallies', disabled: !s.present || !s.own_county, run: act(ui, () => wildVerbsInspect(api, sid), 'Cannot inspect tallies right now.', (r) => { const m = r.note || r.message || (r.found || r.skim || r.caught ? 'Skimming caught in the tallies; a case is entered on your roll.' : 'Tallies and loads stand honest.'); return [m, m]; }) },
      });
      if (goodsList.length > 1) {
        rows.push({
          title: `Requisition good: ${curLabel}`, note: 'Choose a material this site supplies from county stock',
          button: { text: 'Switch good', run: async () => { const i = goodsList.indexOf(reqGood); reqGood = goodsList[(i + 1) % goodsList.length]; return null; } },
        });
      }
      rows.push({
        title: `Requisition ${curLabel} (2)`,
        note: !s.present ? 'Stand on site to requisition stock' : !s.own_county ? "Another lord's works" : 'Draw emergency stock to county works or castle cellar (once a week)',
        button: { text: 'Requisition', disabled: !s.present || !s.own_county, run: act(ui, () => wildVerbsRequisition(api, sid, reqGood, 2), 'Requisition refused.', (r) => { const m = r.note || r.message || `You requisition ${r.qty ?? 2} ${curLabel.toLowerCase()} for the county.`; return [m, m]; }) },
      });
    } else if (s.archetype === 'frontier') {
      if (w?.flood || w?.ice || w?.storm || w?.label) {
        rows.push({ title: w.flood ? 'Flood warning ⚠' : w.ice ? 'River ice warning ⚠' : w.storm ? 'Storm weather ⚠' : 'Conditions', note: w.label || (w.flood ? 'High water threatens the crossing.' : w.ice ? 'Ice jams the crossing.' : 'Foul weather sweeps the wilds.') });
      }
      const isHunt = /hunter|alpine|ranger/i.test(s.kind) || acts.has('wild_hunt') || acts.has('hunt');
      const isRanger = /ranger/i.test(s.kind) || acts.has('ranger_intel') || acts.has('ranger');
      const isCross = /ferry|crossing/i.test(s.kind) || acts.has('crossing') || acts.has('sightings') || acts.has('night_bribe') || acts.has('shelter');
      const isShelter = /ferry|crossing|fishing|alpine|hunter|ranger/i.test(s.kind) || acts.has('storm_shelter') || acts.has('shelter');
      if (isHunt) {
        if (npcs.length) rows.push({ title: `Hunting companion: ${comp ? comp.name : 'Alone'}`, note: 'Hunt solo or invite a present soul', button: { text: 'Change', run: async () => { compIdx = compIdx + 1 >= npcs.length ? -1 : compIdx + 1; return null; } } });
        rows.push({
          title: 'Hunt the wilds', note: s.own_county ? 'Ride out for a playable local hunt (once a day)' : "Foreign lord's woods — poaching risks a witness!",
          button: { text: 'Hunt', disabled: !s.present, run: launchLocalHunt(api, ui, { site_id: sid, companion_cids: comp ? [comp.cid] : [] }, 'The hunt yields nothing.') },
        });
      }
      if (isRanger) {
        rows.push({
          title: 'Ask Ranger for sightings', note: 'Gather local-county traveller sightings and hidden trail signs',
          button: { text: 'Ask Ranger', disabled: !s.present, run: act(ui, () => wildVerbsRanger(api, sid), 'The ranger has nothing to report.', (r) => { sightings = r.sightings ?? []; const rev = r.revealed ? ' Hidden outlaw sign marked on your map!' : ''; const m = r.note || r.message || `${sightings.length ? `Sightings: ${sightings.slice(0, 3).join('; ')}.` : 'Local patrol notes shared.'}${rev}`; return [m, m]; }) },
        });
      }
      if (isCross) {
        rows.push(
          {
            title: 'River & road sightings', note: 'Ask who crossed the water or passed the road lately',
            button: { text: 'Sightings', disabled: !s.present, run: act(ui, () => wildVerbsCrossing(api, sid, 'sightings'), 'No sightings to share.', (r) => { sightings = r.sightings ?? []; const m = r.note || r.message || (sightings.length ? `Crossings: ${sightings.slice(0, 3).join('; ')}.` : 'The crossing has been quiet.'); return [m, m]; }) },
          },
          { title: `Night crossing bribe: ${fmtLSD(bribeD)}`, note: 'Coin offered to cross quietly after dark', price: fmtLSD(bribeD), button: { text: 'Change sum', run: async () => { bribeD = bribeD === 12 ? 24 : bribeD === 24 ? 60 : 12; return null; } } },
          {
            title: 'Night crossing bribe', note: 'Slip coin for a quiet crossing (witnessed bribery is a crime)', price: fmtLSD(bribeD),
            button: { text: 'Pay bribe', disabled: !s.present, run: act(ui, () => wildVerbsCrossing(api, sid, 'night_bribe', bribeD), 'They refuse your coin.', (r) => { const m = r.note || r.message || `You pay ${fmtLSD(r.paid_d ?? r.paid ?? bribeD)} for a quiet crossing${r.witnessed ? ' — witnessed!' : '.'}`; return [m, m]; }) },
          },
        );
      }
      if (isShelter) {
        const foul = Boolean(w?.storm || w?.flood || w?.ice);
        rows.push({
          title: 'Storm shelter', note: foul ? 'Take dry, warm refuge from the weather (once a day)' : 'Available during storm, flood, or hard freeze',
          button: { text: 'Take shelter', disabled: !s.present || !foul, run: act(ui, () => (isCross ? wildVerbsCrossing(api, sid, 'shelter') : wildVerbsShelter(api, sid)), 'No shelter is offered right now.', (r) => { const m = r.note || r.message || 'You shelter from the weather and recover warmth.'; return [m, m]; }) },
        });
      }
      for (const line of sightings.slice(0, 6)) rows.push({ title: line, note: 'Reported sighting' });
    } else if (s.archetype === 'barter') {
      for (const it of s.barter_items ?? []) {
        rows.push({
          title: it.name, note: `${s.kind} specialty ware`, price: fmtLSD(it.price_d),
          button: {
            text: `Buy (${it.price_d}d)`, disabled: !s.present,
            run: act(ui, () => wildVerbsBarter(api, sid, it.key), 'The trader will not sell that.', (r) => {
              if (r.sightings?.length) sightings = r.sightings;
              const news = r.sightings?.length ? ` Tidings: ${r.sightings.slice(0, 3).join('; ')}.` : '';
              const m = (r.note || r.message || `You buy ${r.item_name ?? r.name ?? it.name} for ${fmtLSD(r.paid_d ?? r.paid ?? it.price_d)}.`) + news;
              return [m, m];
            }),
          },
        });
      }
      if (!(s.barter_items ?? []).length) rows.push({ title: 'No specialty wares', note: 'Nothing is set out for barter just now.' });
      for (const line of sightings.slice(0, 6)) rows.push({ title: line, note: 'Road tiding' });
    } else if (s.archetype === 'clandestine') {
      const stash = s.stash_items ?? [], carried = (inv?.items ?? []).filter(isStashableItem).slice(0, 6);
      rows.push({ title: '— Dead-Drop Stash —', note: s.present ? 'Hide or retrieve items beyond castle search reach' : 'Stand on site to use the dead-drop' });
      for (const st of stash) {
        rows.push({ title: st.name, note: 'Hidden in dead-drop', button: { text: 'Take', disabled: !s.present, run: act(ui, () => wildVerbsStash(api, sid, 'take', st.id), 'Could not take that item.', (r) => { const m = r.note || r.message || `You retrieve ${st.name} from the dead-drop.`; return [m, m]; }) } });
      }
      for (const it of carried) {
        rows.push({ title: `Deposit: ${it.name}`, note: 'Leave in this dead-drop', button: { text: 'Deposit', run: act(ui, () => wildVerbsStash(api, sid, 'deposit', it.id), 'Could not stash that item.', (r) => { const m = r.note || r.message || `You hide ${it.name} in the dead-drop.`; return [m, m]; }) } });
      }
      if (!stash.length && !carried.length) rows.push({ title: 'Dead-drop empty', note: 'No stashed items here or carried items to hide.' });
      for (const n of npcs.slice(0, 4)) {
        rows.push({ title: `Private rendezvous: ${n.name}`, note: 'Speak away from keep earshot (rangers may spot you)', button: { text: 'Meet quietly', disabled: !s.present, run: act(ui, () => wildVerbsRendezvous(api, sid, n.cid), 'No private meeting can be had here.', (r) => { const m = r.note || r.message || `You hold a clandestine meeting with ${n.name}${r.spotted ? ' — a local ranger may have spotted you!' : '.'}`; return [m, m]; }) } });
      }
      const isBarrow = /burial mound/i.test(s.kind);
      rows.push({
        title: isBarrow ? 'Search / Salvage Barrow ⚠' : 'Search / Salvage site',
        note: s.salvaged ? 'Already searched' : isBarrow ? (salvageArm ? 'SACRILEGE WARNING — disturbing the dead is a grave sin!' : 'Sacrilege warning: rifling a burial mound incurs sin and stress') : 'Search the site for salvage (once per site)',
        button: {
          text: isBarrow && salvageArm ? 'Confirm Disturb' : 'Search / Salvage', disabled: !s.present || s.salvaged,
          run: async () => {
            if (isBarrow && !salvageArm) { salvageArm = true; return 'Sacrilege warning: disturbing a burial mound is a grave sin. Press "Confirm Disturb" to proceed.'; }
            salvageArm = false;
            return act(ui, () => wildVerbsSalvage(api, sid), 'Nothing of use remains here.', (r) => { const m = r.note || r.message || (r.item_name || r.name ? `You recover ${r.item_name ?? r.name}${r.sacrilege ? ' — the sacrilege weighs on your soul!' : '.'}` : 'You search the site thoroughly.'); return [m, m]; })();
          },
        },
      });
      rows.push({
        title: 'Storm shelter', note: w?.storm ? 'Take dry, warm refuge from the storm (once a day)' : 'Shelter is available during storms',
        button: { text: 'Take shelter', disabled: !s.present || !w?.storm, run: act(ui, () => wildVerbsShelter(api, sid), 'No shelter is needed right now.', (r) => { const m = r.note || r.message || 'You shelter from the storm and recover warmth.'; return [m, m]; }) },
      });
    }
    return { head: `${s.kind || 'Wild Site'}${s.own_county ? ' · your county' : ''}`, rows, foot: s.present ? 'Actions here take place on site.' : 'Approach the site in person to act.' };
  }, coinChanged);
}

/** Castle estate grounds panel: Fishponds, Deer Park & Dovecote actions (Epic 4). */
export function openEstateFeaturePanel(api: BackendAPI, ui: UIOverlay, fortId: string, npcs: { cid: string; name: string }[] = []): void {
  panel ??= new TownServicePanel(ui.root);
  let compIdx = -1;
  let tidings: string[] = [];
  panel.open('Estate Grounds', async () => {
    const s = await estateState(api, fortId);
    if (!s.ok) return { rows: [], empty: s.reason || 'Estate grounds are unavailable.' };
    const used = new Set(s.used_today ?? []), comp = compIdx >= 0 && compIdx < npcs.length ? npcs[compIdx] : null, rows: ServiceRow[] = [];
    if (s.features?.fishponds) {
      rows.push({
        title: 'Fishponds', note: used.has('fishponds') ? 'Already angled today' : 'Angle at the ponds for fresh fish and ease of mind',
        button: { text: 'Angle at the ponds', disabled: !s.present || used.has('fishponds'), run: act(ui, () => estateAct(api, fortId, 'fishponds'), 'Nothing bites at the ponds.', (r) => { const m = r.note || r.message || 'You angle at the fishponds and land a fresh catch.'; return [m, m]; }) },
      });
    }
    if (s.features?.deer_park) {
      if (npcs.length) rows.push({ title: `Hunting companion: ${comp ? comp.name : 'Alone'}`, note: 'Hunt alone or bring a present soul', button: { text: 'Change', run: async () => { compIdx = compIdx + 1 >= npcs.length ? -1 : compIdx + 1; return null; } } });
      rows.push({
        title: 'Deer Park', note: used.has('deer_park') ? 'Already hunted today' : s.own_county ? 'Ride out for a noble hunt in the enclosed deer park' : 'Foreign deer park — hunting here is poaching!',
        button: { text: 'Hunt in the deer park', disabled: !s.present || used.has('deer_park'), run: launchLocalHunt(api, ui, { fort_id: fortId, companion_cids: comp ? [comp.cid] : [] }, 'No quarry found in the park.') },
      });
    }
    if (s.features?.dovecote) {
      rows.push({
        title: 'Dovecote', note: used.has('dovecote') ? 'Already tended today' : 'Gather squabs for the larder and check carrier tidings',
        button: { text: 'Tend dovecote & tidings', disabled: !s.present || used.has('dovecote'), run: act(ui, () => estateAct(api, fortId, 'dovecote'), 'The dovecote yields nothing.', (r) => { tidings = r.tidings ?? []; const m = r.note || r.message || 'You tend the dovecote, stock the larder, and check the carrier birds.'; return [m, m]; }) },
      });
    }
    for (const t of tidings.slice(0, 6)) rows.push({ title: t, note: 'Carrier tiding' });
    return { head: `Castle Estate${s.own_county ? ' · your county' : ''}`, rows, empty: 'This castle has no fishponds, deer park, or dovecote laid out on its estate.', foot: s.present ? 'Each estate ground may be used once a day.' : 'Stand on the castle grounds to act.' };
  }, coinChanged);
}
