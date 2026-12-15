import { zFloat, type ZHandle } from './zorder';
import { worldDateKey } from '../core/timeBus';
import { wakeHours } from '../core/sun';

/**
 * TAKING TO YOUR BED — the hour you mean to rise.
 *
 * Sleep was the one verb in the game with no door of its own. Right-clicking
 * a bed offered "Sleep — give the night its hours…" and then dropped the
 * player into the free-text SOLO DEED window with "I lie down and rest a
 * while" typed into it, which is a pastime, not a night: it burns some
 * minutes and hands the world back at the same hour. Typing "sleep until
 * morning" reached the same deed lane, which has no notion of morning, so it
 * did nothing at all.
 *
 * What sleep actually needs is the ONE question a night poses — when do you
 * want to be woken — and the server has always been able to answer it
 * (/api/end-scene runs every daily engine across the hours crossed). This is
 * that question, and nothing else.
 *
 * The presets are named in the period's own terms rather than by clock face,
 * because that is how the hour was spoken of; the numbers are there for a
 * player who wants them. Hours already past today are still offered — they
 * simply land tomorrow, which the server works out.
 *
 * The first three follow the SEASON (core/sun wakeHours, on the client's
 * date): "At dawn" is sunrise — past eight in midwinter, before four at
 * midsummer — and "Before light" and "In the morning" hang off it. They were
 * fixed at five, seven and eight, which made "At dawn" in January a rise in
 * the dark and in June a lie-in.
 */

export interface RestChoice {
  /** Minutes past midnight to wake at (0–1439). */
  minute: number;
  /** How the choice reads back in the log ("at first light"). */
  label: string;
  /** KEEP TO YOUR BED (Epic B): not a night but a day abed, for a wounded or
   *  sick lord — the caller sends POST /api/rest/keep_bed instead of the
   *  night's end-scene. `minute` is then meaningless. */
  keepBed?: boolean;
}

function presets(dateKey: string | null): { minute: number; name: string; when: string }[] {
  const w = wakeHours(dateKey);
  return [
    { minute: w.beforeLight, name: 'Before light', when: 'before first light' },
    { minute: w.dawn, name: 'At dawn', when: 'at dawn' },
    { minute: w.morning, name: 'In the morning', when: 'in the morning' },
    { minute: 600, name: 'Late morning', when: 'at the tenth hour' },
    { minute: 720, name: 'At midday', when: 'at noon' },
    { minute: w.dusk, name: 'At dusk', when: 'at dusk' },
  ];
}

/**
 * A NIGHT, NEVER A SEASON. The longest sleep this offers is one turn of the
 * clock — you may lie down at noon and rise at noon, and that is the ceiling.
 *
 * It falls out of the design rather than being imposed on it (you name an
 * HOUR, and an hour is at most a day away), but it is stated here and checked
 * on the server because "sleep" with an open-ended span is exactly the kind of
 * verb that quietly eats a fortnight the first time an edge case slips.
 */
export const MAX_SLEEP_MINUTES = 24 * 60;

/** "9 hours" / "45 minutes" — the span, so the cost is never a surprise. */
function spanWords(fromMinute: number, toMinute: number): string {
  let span = toMinute - fromMinute;
  if (span <= 0) span += 1440; // rolls into tomorrow
  const h = Math.floor(span / 60);
  const m = span % 60;
  if (!h) return `${m} minutes`;
  const hh = `${h} hour${h === 1 ? '' : 's'}`;
  return m ? `${hh} ${m} min` : hh;
}

/** "8:05 in the morning" — the game's own clock voice, for the prompt line. */
function clockWords(minute: number): string {
  const h = Math.floor(minute / 60) % 24;
  const m = minute % 60;
  const hh = h % 12 === 0 ? 12 : h % 12;
  const mm = m.toString().padStart(2, '0');
  const part = h < 12 ? 'in the morning' : h < 17 ? 'in the afternoon' : h < 21 ? 'in the evening' : 'at night';
  return `${hh}:${mm} ${part}`;
}

export class RestPopup {
  private readonly root: HTMLElement;
  private readonly body: HTMLElement;
  private readonly opts: HTMLElement;
  private readonly custom: HTMLInputElement;
  private readonly abed: HTMLElement;
  private readonly z: ZHandle;
  private resolve: ((choice: RestChoice | null) => void) | null = null;

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'rest-pop';
    this.root.style.display = 'none';
    this.root.innerHTML =
      `<div class="rp-title">Take to your bed</div>` +
      `<div class="rp-body"></div>` +
      `<div class="rp-opts"></div>` +
      // Epic B: a wounded or sick lord may keep to his bed a whole day.
      `<div class="rp-abed" style="display:none">` +
      `<span class="rp-abed-why"></span>` +
      `<button class="dlg-btn dlg-chip rp-abed-go" type="button">Keep to your bed a day</button>` +
      `</div>` +
      `<div class="rp-custom">` +
      `<label>Or name the hour</label>` +
      `<input class="rp-time" type="time" step="900" value="08:00" />` +
      `<span class="rp-span"></span>` +
      `<button class="dlg-btn dlg-chip rp-go" type="button">Sleep</button>` +
      `</div>` +
      `<button class="rp-cancel" type="button">Stay up a while</button>`;
    parent.appendChild(this.root);
    this.body = this.root.querySelector('.rp-body') as HTMLElement;
    this.opts = this.root.querySelector('.rp-opts') as HTMLElement;
    this.custom = this.root.querySelector('.rp-time') as HTMLInputElement;
    this.abed = this.root.querySelector('.rp-abed') as HTMLElement;
    // Settles the ask() promise like every other choice (the caller awaits).
    (this.root.querySelector('.rp-abed-go') as HTMLButtonElement).addEventListener('click', () =>
      this.finish({ minute: -1, label: 'a day abed', keepBed: true }),
    );
    this.z = zFloat(this.root);

    (this.root.querySelector('.rp-cancel') as HTMLButtonElement).addEventListener(
      'click',
      () => this.finish(null),
    );
    (this.root.querySelector('.rp-go') as HTMLButtonElement).addEventListener('click', () => {
      const [h, m] = (this.custom.value || '08:00').split(':').map((n) => parseInt(n, 10));
      if (Number.isNaN(h) || Number.isNaN(m)) return;
      const minute = ((h * 60 + m) % 1440 + 1440) % 1440;
      this.finish({ minute, label: clockWords(minute) });
    });
    // Escape is "stay up" — never a silent dismissal that leaves the caller
    // waiting on a promise nobody will settle.
    document.addEventListener(
      'keydown',
      (e) => {
        if (e.key === 'Escape' && this.isOpen && !document.body.classList.contains('map-overlay-open')) {
          e.stopPropagation();
          this.finish(null);
        }
      },
      { capture: true },
    );
  }

  get isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  /**
   * Ask when to rise. Resolves with the chosen hour, or null if the player
   * decides to stay up. `nowMinute` is the current world clock, used only to
   * tell them what time it is before they choose.
   */
  ask(
    nowMinute: number,
    where?: string,
    suggest?: number | null,
    opts?: { ailing?: string | null },
  ): Promise<RestChoice | null> {
    this.finish(null); // never stack two questions
    // KEEP TO YOUR BED (Epic B): offered only while he carries a wound or a
    // sickness (`ailing` is his own honest line); bed-rest is what mends.
    const ailing = (opts?.ailing ?? '').trim();
    this.abed.style.display = ailing ? '' : 'none';
    (this.root.querySelector('.rp-abed-why') as HTMLElement).textContent = ailing;
    // "on the a bed" — station names arrive both ways ("Bed", "a pallet"),
    // so peel any article the name already carries before adding ours.
    const bed = (where ?? '').trim().toLowerCase().replace(/^(a|an|the)\s+/, '');
    this.body.textContent =
      `It is ${clockWords(nowMinute)}. ` +
      (bed ? `You lie down on the ${bed}. ` : '') +
      'When would you have them wake you?';
    this.opts.replaceChildren();
    for (const p of presets(worldDateKey())) {
      const b = document.createElement('button');
      b.className = 'dlg-btn dlg-chip';
      // THE SPAN, ON THE BUTTON. An hour already gone by today is a night's
      // sleep and one still ahead is a rest within the day — the difference
      // is hours of a man's life, and reading "at dawn" off a clock face at
      // half past four in the morning is not enough to tell them apart.
      const span = spanWords(nowMinute, p.minute);
      b.textContent = `${p.name} · ${span}`;
      b.title = `Rise ${p.when} (${clockWords(p.minute)}) — ${span} from now`;
      b.addEventListener('click', () =>
        this.finish({ minute: p.minute, label: p.when }),
      );
      this.opts.appendChild(b);
    }
    // Live span for the typed hour, so the custom field is as honest as the
    // presets are.
    const echo = this.root.querySelector('.rp-span') as HTMLElement;
    const paint = (): void => {
      const [h, m] = (this.custom.value || '08:00').split(':').map((n) => parseInt(n, 10));
      echo.textContent =
        Number.isNaN(h) || Number.isNaN(m) ? '' : `— ${spanWords(nowMinute, h * 60 + m)}`;
    };
    this.custom.oninput = paint;
    // Their own words seed the field ("sleep until dawn" → 07:00), so a
    // player who already said when they meant to rise confirms rather than
    // re-answers. The question is still ASKED — the hour is a suggestion the
    // world read off them, not a decision taken on their behalf.
    const seed = suggest ?? 480;
    this.custom.value =
      `${Math.floor(seed / 60).toString().padStart(2, '0')}:` +
      `${(seed % 60).toString().padStart(2, '0')}`;
    paint();
    this.root.style.display = '';
    this.z.raise();
    return new Promise((res) => {
      this.resolve = res;
    });
  }

  private finish(choice: RestChoice | null): void {
    this.root.style.display = 'none';
    const r = this.resolve;
    this.resolve = null;
    r?.(choice);
  }
}
