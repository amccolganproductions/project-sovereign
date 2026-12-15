/**
 * ARRANGE A MEETING — the appointment composer (calendar epic, P4).
 *
 * One composer, three doors: the page (the Orders tab's "Your page" row), a
 * writing desk / escritoire / lectern / map table (the object's menu, after
 * the lord has settled to the board), and the calendar's day view ("Arrange
 * a meeting on this day"). The doors differ only in the `door` the server is
 * told; every one opens this same leaf.
 *
 * A page of the same book as the calendar (CalendarSheet): the folio frame,
 * three columns — who is asked, where, when — and the matter at the foot.
 * The day is picked on a five-week leaf of the almanac (today … +28, the
 * server's horizon) that carries the calendar's own marks, and the hour on
 * the chosen day's waking span: presets in the household's terms, a ribbon
 * of the day's order (the council's and the moot's hours, the meals, his
 * other meetings, the night either side) and a quarter-hour stepper.
 *
 * It writes ONE thing: POST /api/appointment/create. A refusal (422) is
 * shown on the page; a success fires `sovereign:calendar-changed` and opens
 * the calendar on the meeting's day, where the invitees read "sent for"
 * until each one's word comes back. Nothing here speaks for a soul: every
 * fixed string is a label or the household's narration.
 *
 * ESCAPE ORDER. HUDBar makes this BEFORE the calendar, so its capture
 * listener runs first: while the composer is up it takes Esc (and every
 * other key — nothing beneath it, the calendar, a HUD panel or the pause
 * menu, hears one) and closes itself only. It defers to the pause menu and
 * the Controls page, which sit above it.
 */
import {
  appointmentRefusal,
  type AppointmentCreated,
  type AppointmentInvitee,
  type AppointmentVenue,
  type BackendAPI,
  type CalendarDay,
  type CalendarDayPayload,
  type CalendarRow,
  type CalendarToday,
} from '../net/BackendAPI';
import { canonicalDateKey, worldDateKey } from '../core/timeBus';
import { iconSvg } from './icons';
import { sortByLabel } from './listToolbar';
import {
  CalendarSheet,
  GLYPHS,
  MONTHS,
  WEEKDAYS,
  clockPhrase,
  clockWords,
  dayNo,
  isoOf,
  ordinal,
  weekdayOfNo,
  ymdFromNo,
  ymdOf,
} from './CalendarSheet';

/** The server's horizon (appointment_engine.APPT_HORIZON_DAYS). */
const HORIZON_DAYS = 28;
/** appointment_engine.APPT_MAX_INVITEES. */
const MAX_INVITEES = 12;
/** appointment_engine.APPT_PURPOSE_MAX. */
const PURPOSE_MAX = 140;
/** The leaf of the almanac: five weeks from the Monday on or before today
 *  always reach today + 28. */
const LEAF_CELLS = 35;
/** The household's waking span when the day's order is not yet read. */
const FALLBACK_SUN = { rising: 6 * 60, bedtime: 21 * 60 };

const LENGTHS: { min: number; label: string; words: string }[] = [
  { min: 30, label: 'Half an hour', words: 'for half an hour' },
  { min: 60, label: 'An hour', words: 'for an hour' },
  { min: 120, label: 'Two hours', words: 'for two hours' },
];

/** The kinds on a day's order a meeting should not be laid across. */
const SITTING_KINDS = new Set(['council', 'moot', 'shire', 'church_court']);

const VENUE_ICON: Record<string, string> = {
  room: 'door', inn: 'inn', church: 'pray', market: 'purse', hall: 'court',
};

export type AppointmentDoor = 'page' | 'desk';

export interface ComposerOpenOptions {
  door: AppointmentDoor;
  /** Open on this day (ISO or the HUD's "2 Jan, 1066"). */
  date?: string;
}

interface Preset {
  name: string;
  minute: number;
}

/** The hours the household names, on a day whose rising is `rising`. */
function presets(rising: number): Preset[] {
  // An hour after the house is up, on the half hour.
  const early = Math.ceil((rising + 60) / 30) * 30;
  return [
    { name: 'After rising', minute: early },
    { name: 'Morning', minute: 9 * 60 },
    { name: 'Late morning', minute: 11 * 60 },
    { name: 'Midday', minute: 12 * 60 },
    { name: 'Afternoon', minute: 14 * 60 },
    { name: 'Late day', minute: 16 * 60 },
    { name: 'Evening', minute: 19 * 60 },
  ];
}

const esc = (s: string): string =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls = '', html = ''): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (html) e.innerHTML = html;
  return e;
}

function btn(cls: string, html: string): HTMLButtonElement {
  const b = el('button', cls, html);
  b.type = 'button';
  return b;
}

const ico = (name: string, cls = ''): string =>
  `<span class="fo-ico${cls ? ` ${cls}` : ''}" aria-hidden="true">${iconSvg(name)}</span>`;

const corners = (): string =>
  `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>`
  + `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>`;

/** "Edith", "Edith and Wulfric", "Edith, Wulfric and Maud", "Edith, Wulfric and 3 more". */
function namesList(names: string[]): string {
  if (names.length <= 1) return names[0] ?? '';
  if (names.length <= 3) return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  return `${names.slice(0, 2).join(', ')} and ${names.length - 2} more`;
}

/** "the Great Hall" / "St Mary's: Nave" — a room reads with its article. */
function venueWords(v: AppointmentVenue): string {
  if (v.group === 'town') return v.name;
  return /^(the|a|an|my|his|her)\s/i.test(v.name) ? v.name.replace(/^The\s/, 'the ') : `the ${v.name}`;
}

const overlaps = (a0: number, a1: number, b0: number, b1: number): boolean => a0 < b1 && a1 > b0;

export class AppointmentComposer {
  /** The one composer (HUDBar makes it); the doors reach it here. */
  static instance: AppointmentComposer | null = null;

  /** Open the composer from any door. A no-op before HUDBar made it. */
  static open(o: ComposerOpenOptions): void {
    AppointmentComposer.instance?.open(o);
  }

  private api: BackendAPI | null = null;

  // ---- what the lord has chosen -----------------------------------------
  private door: AppointmentDoor = 'page';
  private picked: string[] = [];
  private venueId: string | null = null;
  private dayIso: string | null = null;
  private minute: number | null = null;
  private duration = 60;
  private purpose = '';
  private filter = '';

  // ---- what has been read -----------------------------------------------
  private invitees: AppointmentInvitee[] | null = null;
  private venues: AppointmentVenue[] | null = null;
  private readFailed = { who: false, where: false };
  private today: CalendarToday | null = null;
  private leafStartNo: number | null = null;
  private leafDays = new Map<string, CalendarDay>();
  private order: CalendarDayPayload | null = null;
  private seq = { open: 0, day: 0 };

  // ---- the submit -------------------------------------------------------
  private sending = false;
  private refusal: string | null = null;
  private sent: AppointmentCreated | null = null;

  // ---- the page ---------------------------------------------------------
  private veil: HTMLElement | null = null;
  private sheet: HTMLElement | null = null;
  private subEl: HTMLElement | null = null;
  private whoHost: HTMLElement | null = null;
  private whoCount: HTMLElement | null = null;
  private whereHost: HTMLElement | null = null;
  private whenHost: HTMLElement | null = null;
  private footHost: HTMLElement | null = null;

  constructor(private readonly parent: HTMLElement) {
    AppointmentComposer.instance = this;
    // For the console and the look bench.
    (window as unknown as { __sovereignAppointments?: typeof AppointmentComposer }).__sovereignAppointments =
      AppointmentComposer;
    window.addEventListener('keydown', (e) => this.onKey(e), true);
  }

  connect(api: BackendAPI): void {
    this.api = api;
  }

  get isOpen(): boolean {
    return this.veil !== null;
  }

  // ---- keys ---------------------------------------------------------------

  private onKey(e: KeyboardEvent): void {
    if (!this.isOpen) return;
    const body = document.body.classList;
    // The pause menu and the Controls page sit above the composer: theirs.
    if (body.contains('menu-open') || body.contains('controls-open')) return;
    if ([...document.querySelectorAll<HTMLElement>('.ctx-menu, .radial-menu')].some((m) => m.style.display !== 'none')) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.close();
      return;
    }
    // F1 / ? raise the Controls page over it; F3 the perf readout.
    if (/^F\d+$/.test(e.key)) return;
    const t = e.target as HTMLElement | null;
    const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    if (!typing && e.key === '?') return;
    // Otherwise the composer owns the keyboard: nothing fires beneath it.
    // (The default still runs — a typed letter still lands in its box.)
    e.stopImmediatePropagation();
  }

  // ---- open / close -------------------------------------------------------

  open(o: ComposerOpenOptions): void {
    const fresh = !this.veil;
    this.door = o.door;
    const asked = ymdOf(o.date ?? null);
    if (fresh) {
      this.picked = [];
      this.venueId = null;
      this.minute = null;
      this.duration = 60;
      this.purpose = '';
      this.filter = '';
      this.refusal = null;
      this.sent = null;
      this.sending = false;
      this.order = null;
      // Who stands within reach, and where he may receive them, change as
      // he moves: read afresh every time the composer opens.
      this.invitees = null;
      this.venues = null;
      this.dayIso = asked ? isoOf(asked) : null;
      this.veil = this.build();
      this.parent.appendChild(this.veil);
      document.body.classList.add('appt-open');
      this.sheet?.focus({ preventScroll: true });
    } else if (asked) {
      this.pickDay(isoOf(asked));
    }
    this.paintSub();
    void this.load();
  }

  close(): void {
    this.veil?.remove();
    this.veil = this.sheet = this.subEl = null;
    this.whoHost = this.whoCount = this.whereHost = this.whenHost = this.footHost = null;
    document.body.classList.remove('appt-open');
    this.seq.open++;
    this.seq.day++;
  }

  // ---- reading ------------------------------------------------------------

  private async load(): Promise<void> {
    const api = this.api;
    if (!api || !this.isOpen) return;
    const mine = ++this.seq.open;
    this.readFailed = { who: false, where: false };
    const who = api.appointmentInvitees().then((r) => r.invitees).catch((err) => {
      console.warn('[appointment] invitees unread:', err);
      this.readFailed.who = true;
      return null;
    });
    const where = api.appointmentVenues().then((r) => r.venues).catch((err) => {
      console.warn('[appointment] venues unread:', err);
      this.readFailed.where = true;
      return null;
    });
    // Today first (the leaf hangs off it), then the leaf's marks.
    const known = ymdOf(worldDateKey());
    if (known && this.leafStartNo === null) {
      this.leafStartNo = dayNo(known) - weekdayOfNo(dayNo(known));
    }
    this.paintAll();
    let cal = null;
    try {
      cal = await api.calendar(undefined, 1);
    } catch (err) {
      console.warn('[appointment] the almanac unread:', err);
    }
    if (mine !== this.seq.open || !this.isOpen) return;
    if (cal) {
      this.today = cal.today;
      const t = ymdOf(cal.today.iso);
      if (t) this.leafStartNo = dayNo(t) - weekdayOfNo(dayNo(t));
    }
    if (!this.dayIso || !this.dayAllowed(this.dayIso)) this.dayIso = this.defaultDay();
    this.paintWhen();
    if (this.dayIso) void this.loadDay(this.dayIso);
    const leaf = this.leafStartNo !== null
      ? api.calendar(isoOf(ymdFromNo(this.leafStartNo)), LEAF_CELLS).catch(() => null)
      : Promise.resolve(null);
    const [inv, ven, lf] = await Promise.all([who, where, leaf]);
    if (mine !== this.seq.open || !this.isOpen) return;
    this.invitees = inv ?? [];
    this.venues = ven ?? [];
    this.picked = this.picked.filter((c) => this.invitees?.some((i) => i.id === c));
    if (this.venueId && !this.venues.some((v) => v.id === this.venueId)) this.venueId = null;
    this.leafDays.clear();
    for (const d of lf?.days ?? []) this.leafDays.set(canonicalDateKey(d.iso), d);
    this.paintAll();
  }

  private async loadDay(iso: string): Promise<void> {
    const api = this.api;
    if (!api) return;
    const mine = ++this.seq.day;
    try {
      const o = await api.calendarDay(iso);
      if (mine !== this.seq.day || !this.isOpen || this.dayIso !== iso) return;
      this.order = o;
    } catch (err) {
      if (mine !== this.seq.day || !this.isOpen) return;
      console.warn('[appointment] the day unread:', err);
      this.order = null;
    }
    // An hour the new day cannot hold (night, gone by) is let go.
    if (this.minute !== null && this.hourBar(this.minute) !== null) this.minute = null;
    this.paintWhen();
    this.paintFoot();
  }

  // ---- the rules the server keeps, kept here first -------------------------

  private get todayNo(): number | null {
    const t = ymdOf(this.today?.iso ?? worldDateKey());
    return t ? dayNo(t) : null;
  }

  private get nowAbs(): number | null {
    const n = this.todayNo;
    return n === null ? null : n * 1440 + (this.today?.minute ?? 0);
  }

  private dayAllowed(iso: string): boolean {
    const v = ymdOf(iso);
    const t = this.todayNo;
    if (!v || t === null) return true;
    const n = dayNo(v);
    return n >= t && n <= t + HORIZON_DAYS;
  }

  /** Today while the household still has an hour ahead of it, else tomorrow. */
  private defaultDay(): string | null {
    const t = this.todayNo;
    if (t === null) return null;
    const late = (this.today?.minute ?? 0) >= FALLBACK_SUN.bedtime - 90;
    return isoOf(ymdFromNo(late ? t + 1 : t));
  }

  private sun(): { rising: number; bedtime: number } {
    const o = this.order;
    if (o && this.dayIso && canonicalDateKey(o.iso) === this.dayIso) {
      return { rising: o.sun.rising, bedtime: o.sun.bedtime };
    }
    return FALLBACK_SUN;
  }

  /** Why an hour cannot be had on the chosen day, or null when it can. */
  private hourBar(minute: number): string | null {
    const v = ymdOf(this.dayIso);
    const now = this.nowAbs;
    const { rising, bedtime } = this.sun();
    if (minute < rising || minute >= bedtime) return 'the household is abed';
    if (v && now !== null) {
      const at = dayNo(v) * 1440 + minute;
      if (at <= now) return 'already gone by';
      if (at > now + HORIZON_DAYS * 1440) return 'too far ahead';
    }
    return null;
  }

  /** The chosen day's rows a meeting at `minute` would lie across. */
  private clashes(minute: number, dur = this.duration): CalendarRow[] {
    const o = this.order;
    if (!o || !this.dayIso || canonicalDateKey(o.iso) !== this.dayIso) return [];
    return o.rows.filter((r) => (SITTING_KINDS.has(r.kind) || r.kind === 'appointment')
      && overlaps(minute, minute + dur, r.minute, r.until ?? r.minute + 60));
  }

  private clashWords(rows: CalendarRow[]): string {
    const r = rows[0];
    if (!r) return '';
    if (r.kind === 'council') return 'the council sits';
    if (r.kind === 'moot') return 'the moot sits';
    if (r.kind === 'appointment') return 'another meeting';
    return r.title.toLowerCase();
  }

  // ---- the frame ----------------------------------------------------------

  private build(): HTMLElement {
    const veil = el('div', 'appt-veil');
    const sheet = el('div', 'appt-sheet fo-frame');
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-label', 'Arrange a meeting');
    sheet.tabIndex = -1;
    sheet.innerHTML =
      corners()
      + '<button class="appt-close" type="button" title="Close (Esc)" aria-label="Close">✕</button>'
      + '<header class="appt-title"><div class="fo-kicker">Arrange a Meeting</div>'
      + `<div class="fo-div">${ico('lozenge')}</div>`
      + '<div class="fo-sub appt-sub"></div></header>';
    this.subEl = sheet.querySelector('.appt-sub');
    (sheet.querySelector('.appt-close') as HTMLElement).addEventListener('click', () => this.close());

    const body = el('div', 'appt-body');
    const col = (cls: string, icon: string, head: string): [HTMLElement, HTMLElement, HTMLElement] => {
      const c = el('section', `appt-col ${cls}`);
      const h = el('div', 'appt-h', `${ico(icon)}<span>${head}</span>`);
      const host = el('div', 'appt-colbody');
      c.append(h, host);
      body.appendChild(c);
      return [c, h, host];
    };
    const [, whoHead, whoHost] = col('appt-who', 'known', 'Who is asked');
    this.whoCount = el('span', 'appt-count');
    whoHead.appendChild(this.whoCount);
    this.whoHost = whoHost;
    [, , this.whereHost] = col('appt-where', 'door', 'Where');
    [, , this.whenHost] = col('appt-when', 'minute', 'When');
    sheet.appendChild(body);

    // The foot: the matter, then what is about to be sent and the send.
    const foot = el('div', 'appt-foot');
    const matter = el('label', 'appt-matter');
    matter.appendChild(el('span', 'appt-matter-l', 'The matter <small>(optional)</small>'));
    const box = el('span', 'appt-matter-box');
    const input = el('input', 'appt-input');
    input.type = 'text';
    input.maxLength = PURPOSE_MAX;
    input.placeholder = 'In your own words';
    input.spellcheck = true;
    input.setAttribute('aria-label', 'The matter (optional)');
    const counter = el('span', 'appt-counter', `0/${PURPOSE_MAX}`);
    input.addEventListener('input', () => {
      this.purpose = input.value.slice(0, PURPOSE_MAX);
      counter.textContent = `${this.purpose.length}/${PURPOSE_MAX}`;
      this.paintFoot();
    });
    box.append(input, counter);
    matter.appendChild(box);
    this.footHost = el('div', 'appt-send');
    foot.append(matter, this.footHost);
    sheet.appendChild(foot);

    veil.appendChild(sheet);
    this.sheet = sheet;
    return veil;
  }

  private paintSub(): void {
    if (!this.subEl) return;
    this.subEl.textContent = this.door === 'desk'
      ? 'Written at your desk — your page carries the asks'
      : 'Your page carries the asks';
  }

  private paintAll(): void {
    this.paintWho();
    this.paintWhere();
    this.paintWhen();
    this.paintFoot();
  }

  // ---- who is asked -------------------------------------------------------

  private paintWho(): void {
    const host = this.whoHost;
    if (!host) return;
    if (this.whoCount) {
      this.whoCount.textContent = this.picked.length ? `${this.picked.length} asked` : '';
    }
    const list = this.invitees;
    if (list === null) {
      host.replaceChildren(el('div', 'appt-wait', 'Calling the names to mind…'));
      return;
    }
    if (!list.length) {
      host.replaceChildren(el('div', 'appt-wait', this.readFailed.who
        ? 'The names could not be called to mind just now.'
        : 'Nobody you know stands within your page’s reach.'));
      return;
    }
    const keepScroll = host.querySelector('.appt-people')?.scrollTop ?? 0;
    const frag: HTMLElement[] = [];
    if (list.length > 8) {
      const find = el('input', 'appt-input appt-find');
      find.type = 'search';
      find.placeholder = 'Find a name';
      find.setAttribute('aria-label', 'Find a name');
      find.value = this.filter;
      find.addEventListener('input', () => {
        this.filter = find.value;
        this.paintPeople();
      });
      frag.push(find);
    }
    const people = el('div', 'appt-people');
    people.setAttribute('role', 'group');
    people.setAttribute('aria-label', 'Who is asked');
    frag.push(people);
    host.replaceChildren(...frag);
    this.paintPeople();
    people.scrollTop = keepScroll;
  }

  private paintPeople(): void {
    const people = this.whoHost?.querySelector<HTMLElement>('.appt-people');
    const list = this.invitees;
    if (!people || !list) return;
    const q = this.filter.trim().toLowerCase();
    const filtered = q
      ? list.filter((p) => p.name.toLowerCase().includes(q)
        || p.roles.some((r) => String(r).toLowerCase().includes(q)))
      : list;
    const shown = sortByLabel(filtered, (p) => p.name);
    const full = this.picked.length >= MAX_INVITEES;
    const rows: HTMLElement[] = shown.map((p) => {
      const on = this.picked.includes(p.id);
      const row = btn(`appt-person${on ? ' on' : ''}`, '');
      row.setAttribute('role', 'checkbox');
      row.setAttribute('aria-checked', String(on));
      row.dataset.cid = p.id;
      const role = p.roles.filter(Boolean).slice(0, 2).join(' · ');
      const tags: string[] = [];
      if (p.obeys) tags.push('<span class="appt-tag t-obeys" title="Bound to you: answers yes without being asked">will obey</span>');
      if (p.councillor) tags.push('<span class="appt-tag t-council" title="Sits on your council">council</span>');
      row.innerHTML =
        '<span class="appt-box" aria-hidden="true"></span>'
        + `<span class="appt-pn"><span class="appt-name">${esc(p.name)}</span>`
        + `${role ? `<span class="appt-role">${esc(role)}</span>` : ''}</span>`
        + (tags.length ? `<span class="appt-tags">${tags.join('')}</span>` : '');
      if (!on && full) {
        row.disabled = true;
        row.title = `No more than ${MAX_INVITEES} may be asked`;
      }
      row.addEventListener('click', () => {
        if (this.picked.includes(p.id)) this.picked = this.picked.filter((c) => c !== p.id);
        else if (this.picked.length < MAX_INVITEES) this.picked = [...this.picked, p.id];
        this.refusal = null;
        const keep = people.scrollTop;
        this.paintPeople();
        people.scrollTop = keep;
        if (this.whoCount) this.whoCount.textContent = this.picked.length ? `${this.picked.length} asked` : '';
        this.paintFoot();
      });
      return row;
    });
    if (!rows.length) rows.push(el('div', 'appt-wait appt-wait-sm', 'No name answers to that.'));
    people.replaceChildren(...rows);
  }

  // ---- where --------------------------------------------------------------

  private paintWhere(): void {
    const host = this.whereHost;
    if (!host) return;
    const list = this.venues;
    if (list === null) {
      host.replaceChildren(el('div', 'appt-wait', 'Looking about the place…'));
      return;
    }
    if (!list.length) {
      host.replaceChildren(el('div', 'appt-wait', this.readFailed.where
        ? 'The places could not be named just now.'
        : 'There is nowhere here to receive them.'));
      return;
    }
    const keep = host.querySelector('.appt-places')?.scrollTop ?? 0;
    const wrap = el('div', 'appt-places');
    const groups: { key: 'here' | 'town'; head: string }[] = [
      { key: 'here', head: list.find((v) => v.group === 'here')?.structure_name || 'Here' },
      { key: 'town', head: 'In the town' },
    ];
    for (const g of groups) {
      const vs = list.filter((v) => v.group === g.key);
      if (!vs.length) continue;
      wrap.appendChild(el('div', 'appt-gh',
        g.key === 'here' ? `<span>Here</span><small>${esc(g.head)}</small>` : `<span>${esc(g.head)}</span>`));
      for (const v of vs) {
        const on = this.venueId === v.id;
        const row = btn(`appt-place${on ? ' on' : ''}`, '');
        row.setAttribute('role', 'radio');
        row.setAttribute('aria-checked', String(on));
        row.dataset.id = v.id;
        // A town venue's name is "St Mary's: Nave" — the house, then its room.
        const [house, room] = v.group === 'town' && v.name.includes(': ')
          ? [v.name.slice(0, v.name.indexOf(': ')), v.name.slice(v.name.indexOf(': ') + 2)]
          : [v.name, ''];
        const tag = v.council ? '<span class="appt-tag t-council">the council’s</span>'
          : v.own ? '<span class="appt-tag t-own">yours</span>' : '';
        row.innerHTML =
          `<span class="appt-pi">${iconSvg(v.council ? 'council' : VENUE_ICON[v.kind] ?? 'door')}</span>`
          + `<span class="appt-pn"><span class="appt-name">${esc(house)}</span>`
          + `${room ? `<span class="appt-role">${esc(room)}</span>` : ''}</span>${tag}`;
        row.addEventListener('click', () => {
          this.venueId = v.id;
          this.refusal = null;
          this.paintWhere();
          this.paintFoot();
        });
        wrap.appendChild(row);
      }
    }
    host.replaceChildren(wrap);
    wrap.scrollTop = keep;
  }

  // ---- when ---------------------------------------------------------------

  private pickDay(iso: string): void {
    if (!this.dayAllowed(iso)) return;
    this.dayIso = iso;
    this.refusal = null;
    this.order = null;
    this.paintWhen();
    this.paintFoot();
    void this.loadDay(iso);
  }

  private pickMinute(m: number): void {
    if (this.hourBar(m) !== null) return;
    this.minute = m;
    this.refusal = null;
    this.paintWhen();
    this.paintFoot();
  }

  private paintWhen(): void {
    const host = this.whenHost;
    if (!host) return;
    const wrap = el('div', 'appt-whenwrap');
    wrap.append(this.leafEl(), this.dayLineEl(), this.hoursEl(), this.ribbonEl(), this.lengthEl());
    host.replaceChildren(wrap);
  }

  /** Five weeks of the almanac, today … +28 open, the calendar's marks on. */
  private leafEl(): HTMLElement {
    const leaf = el('div', 'appt-leaf');
    const start = this.leafStartNo;
    if (start === null) {
      leaf.appendChild(el('div', 'appt-wait appt-wait-sm', 'Consulting the almanac…'));
      return leaf;
    }
    const a = ymdFromNo(start);
    const b = ymdFromNo(start + LEAF_CELLS - 1);
    const months = a.m === b.m ? `${MONTHS[a.m - 1]}` : `${MONTHS[a.m - 1]} · ${MONTHS[b.m - 1]}`;
    leaf.appendChild(el('div', 'appt-lhead', `${months}<span class="appt-lyear">${b.y}</span>`));
    const grid = el('div', 'appt-lgrid');
    ['M', 'T', 'W', 'T', 'F', 'S', 'S'].forEach((w, i) =>
      grid.appendChild(el('span', `appt-lwd${i === 6 ? ' sun' : ''}`, w)));
    const t = this.todayNo;
    for (let i = 0; i < LEAF_CELLS; i++) {
      const no = start + i;
      const v = ymdFromNo(no);
      const iso = isoOf(v);
      const day = this.leafDays.get(iso);
      const kinds = new Set((day?.entries ?? []).map((e) => e.kind));
      const open = t === null || (no >= t && no <= t + HORIZON_DAYS);
      const cell = btn('appt-lday', '');
      cell.dataset.iso = iso;
      if (!open) cell.disabled = true;
      if (t !== null && no === t) cell.classList.add('today');
      if (this.dayIso === iso) cell.classList.add('on');
      if (i % 7 === 6) cell.classList.add('sun');
      if (kinds.has('feast')) cell.classList.add('red');
      // A new month's first day carries its month, so the leaf reads across.
      const num = v.d === 1 && i > 0 ? `${v.d}<small>${MONTHS[v.m - 1].slice(0, 3)}</small>` : String(v.d);
      let marks = '';
      if ([...kinds].some((k) => SITTING_KINDS.has(k))) marks += '<span class="appt-lmk dot"></span>';
      if (kinds.has('appointment')) marks += `<span class="appt-lmk k-appointment">${GLYPHS.appointment}</span>`;
      cell.innerHTML = `<span class="appt-lnum">${num}</span>${marks ? `<span class="appt-lmks">${marks}</span>` : ''}`;
      const words = (day?.entries ?? []).map((e) => (e.minute !== undefined
        ? `${clockWords(e.minute).t} — ${e.title}` : e.title));
      cell.title = `${WEEKDAYS[weekdayOfNo(no)]}, the ${ordinal(v.d)} of ${MONTHS[v.m - 1]}`
        + (words.length ? `\n${words.join('\n')}` : '')
        + (open ? '' : t !== null && no < t ? '\nGone by' : '\nMore than four weeks off');
      cell.addEventListener('click', () => this.pickDay(iso));
      grid.appendChild(cell);
    }
    leaf.appendChild(grid);
    return leaf;
  }

  /** "Thursday, the 5th of January" — and what already stands on it. */
  private dayLineEl(): HTMLElement {
    const line = el('div', 'appt-dayline');
    const v = ymdOf(this.dayIso);
    if (!v) return line;
    const no = dayNo(v);
    const t = this.todayNo;
    const rel = t === null ? '' : no === t ? 'today' : no === t + 1 ? 'tomorrow' : '';
    line.innerHTML =
      `<span class="appt-dl-wd">${WEEKDAYS[weekdayOfNo(no)]}</span>`
      + `<span class="appt-dl-d">the ${ordinal(v.d)} of ${MONTHS[v.m - 1]}</span>`
      + (rel ? `<span class="appt-dl-rel">${rel}</span>` : '');
    const day = this.leafDays.get(isoOf(v));
    const feast = day?.entries.find((e) => e.kind === 'feast');
    if (feast) line.appendChild(el('span', 'appt-dl-note k-feast', esc(feast.title)));
    return line;
  }

  private hoursEl(): HTMLElement {
    const box = el('div', 'appt-hours');
    const { rising } = this.sun();
    for (const p of presets(rising)) {
      const bar = this.hourBar(p.minute);
      const clash = bar ? [] : this.clashes(p.minute);
      const w = clockWords(p.minute);
      const chip = btn(`appt-hour${this.minute === p.minute ? ' on' : ''}${clash.length ? ' clash' : ''}`, '');
      chip.dataset.minute = String(p.minute);
      chip.innerHTML =
        `<span class="appt-hn">${p.name}</span>`
        + `<span class="appt-ht">${bar ? esc(bar === 'the household is abed' ? 'abed' : bar === 'already gone by' ? 'gone by' : 'too far')
          : clash.length ? esc(this.clashWords(clash)) : esc(w.t)}</span>`;
      chip.title = bar ? `${clockPhrase(p.minute)} — ${bar}`
        : clash.length ? `${clockPhrase(p.minute)} — ${clash.map((r) => r.title).join('; ')}`
          : clockPhrase(p.minute);
      if (bar) chip.disabled = true;
      chip.addEventListener('click', () => this.pickMinute(p.minute));
      box.appendChild(chip);
    }
    return box;
  }

  /** The chosen day from rising to bedtime: the sittings, the meals and his
   *  other meetings laid on it, the meeting being made over them. A click
   *  sets the hour (to the quarter). The stepper beneath moves it by one. */
  private ribbonEl(): HTMLElement {
    const box = el('div', 'appt-day');
    const { rising, bedtime } = this.sun();
    const span = Math.max(60, bedtime - rising);
    const pct = (m: number): number => Math.max(0, Math.min(100, ((m - rising) / span) * 100));
    const rib = el('div', 'appt-rib');
    rib.title = 'Choose the hour';
    const o = this.order && this.dayIso && canonicalDateKey(this.order.iso) === this.dayIso ? this.order : null;
    // The hour gone by today is shaded off.
    const now = this.nowAbs;
    const v = ymdOf(this.dayIso);
    if (v && now !== null && dayNo(v) * 1440 + rising < now) {
      const gone = Math.min(bedtime, now - dayNo(v) * 1440);
      const g = el('span', 'appt-rib-gone');
      g.style.width = `${pct(gone)}%`;
      rib.appendChild(g);
    }
    for (const r of o?.rows ?? []) {
      const sit = SITTING_KINDS.has(r.kind);
      if (!sit && r.kind !== 'meal' && r.kind !== 'appointment') continue;
      const until = r.until ?? r.minute + 60;
      if (until <= rising || r.minute >= bedtime) continue;
      const b = el('span', `appt-rib-b k-${r.kind}${sit ? ' sit' : ''}`);
      b.style.left = `${pct(r.minute)}%`;
      b.style.width = `${Math.max(0.8, pct(until) - pct(r.minute))}%`;
      b.title = `${clockWords(r.minute).t} — ${r.title}`;
      if (sit) b.innerHTML = `<span>${r.kind === 'moot' ? 'moot' : r.kind === 'council' ? 'council' : ''}</span>`;
      rib.appendChild(b);
    }
    if (this.minute !== null) {
      const m = el('span', `appt-rib-me${this.clashes(this.minute).length ? ' clash' : ''}`);
      m.style.left = `${pct(this.minute)}%`;
      m.style.width = `${Math.max(1.2, pct(Math.min(bedtime, this.minute + this.duration)) - pct(this.minute))}%`;
      rib.appendChild(m);
    }
    // The hours, every third.
    const ticks = el('div', 'appt-ticks');
    for (let h = Math.ceil(rising / 180) * 3; h * 60 < bedtime; h += 3) {
      if (h * 60 - rising < 40) continue;
      const tk = el('span', 'appt-tick', h === 12 ? 'noon' : String(h % 12 || 12));
      tk.style.left = `${pct(h * 60)}%`;
      ticks.appendChild(tk);
      const ln = el('span', 'appt-rib-tick');
      ln.style.left = `${pct(h * 60)}%`;
      rib.appendChild(ln);
    }
    rib.addEventListener('click', (e) => {
      const r = rib.getBoundingClientRect();
      if (r.width <= 0) return;
      const f = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
      let m = Math.round((rising + f * span) / 15) * 15;
      m = Math.max(Math.ceil(rising / 15) * 15, Math.min(m, Math.floor((bedtime - 1) / 15) * 15));
      this.pickMinute(m);
    });
    const ends = el('div', 'appt-ends');
    ends.innerHTML =
      `<span>${ico('sun')}rises ${esc(clockWords(rising).t)}</span>`
      + `<span>abed ${esc(clockWords(bedtime).t)}${ico('moon')}</span>`;
    box.append(rib, ticks, ends);

    // The stepper: the hour, a quarter at a time.
    const step = el('div', 'appt-step');
    const back = btn('cal-nav appt-stepbtn', ico('chevron-left'));
    back.title = 'A quarter of an hour earlier';
    const fwd = btn('cal-nav appt-stepbtn', ico('chevron-right'));
    fwd.title = 'A quarter of an hour later';
    const shown = el('span', 'appt-steptxt');
    if (this.minute === null) {
      shown.classList.add('none');
      shown.textContent = 'Choose the hour';
    } else {
      const clash = this.clashes(this.minute);
      shown.innerHTML = esc(clockPhrase(this.minute))
        + (clash.length ? `<small class="appt-clash">${esc(this.clashWords(clash))}</small>` : '');
    }
    const move = (by: number): void => {
      const from = this.minute ?? (presets(rising).find((p) => this.hourBar(p.minute) === null)?.minute ?? rising + 60);
      let m = this.minute === null ? from : from + by;
      // Step over what cannot be had, to the next hour that can.
      for (let i = 0; i < 96 && m >= 0 && m < 1440 && this.hourBar(m) !== null; i++) m += by;
      if (m >= 0 && m < 1440 && this.hourBar(m) === null) this.pickMinute(m);
    };
    back.addEventListener('click', () => move(-15));
    fwd.addEventListener('click', () => move(15));
    step.append(back, shown, fwd);
    box.appendChild(step);
    return box;
  }

  private lengthEl(): HTMLElement {
    const row = el('div', 'appt-len');
    row.appendChild(el('span', 'appt-len-l', 'How long'));
    const cap = el('div', 'fo-cap appt-cap');
    for (const l of LENGTHS) {
      const b = btn(`fo-copt${this.duration === l.min ? ' on' : ''}`, l.label);
      b.addEventListener('click', () => {
        this.duration = l.min;
        this.refusal = null;
        this.paintWhen();
        this.paintFoot();
      });
      cap.appendChild(b);
    }
    row.appendChild(cap);
    return row;
  }

  // ---- the foot: what will be sent, and the send ---------------------------

  private missing(): string | null {
    if (!this.picked.length) return 'Choose who is asked.';
    if (!this.venueId) return 'Choose where they are to come.';
    if (!this.dayIso) return 'Choose the day.';
    if (this.minute === null) return 'Choose the hour.';
    return null;
  }

  private paintFoot(): void {
    const host = this.footHost;
    if (!host) return;
    if (this.sent) {
      this.paintSent(host, this.sent);
      return;
    }
    const sum = el('div', 'appt-sum');
    const need = this.missing();
    const names = this.picked.map((c) => this.invitees?.find((i) => i.id === c)?.name ?? 'someone');
    const venue = this.venues?.find((v) => v.id === this.venueId) ?? null;
    const v = ymdOf(this.dayIso);
    const parts: string[] = [];
    if (names.length) parts.push(`<b>${esc(namesList(names))}</b>`);
    if (venue) parts.push(`to ${esc(venueWords(venue))}`);
    if (v) {
      const t = this.todayNo;
      const no = dayNo(v);
      const day = t !== null && no === t ? 'today' : t !== null && no === t + 1 ? 'tomorrow'
        : `on ${WEEKDAYS[weekdayOfNo(no)]} the ${ordinal(v.d)}`;
      parts.push(this.minute !== null ? `${day}, at ${esc(clockPhrase(this.minute))}` : day);
    }
    if (this.minute !== null) parts.push(LENGTHS.find((l) => l.min === this.duration)?.words ?? '');
    sum.innerHTML = parts.length ? `${parts.filter(Boolean).join(', ')}.` : '';
    const note = el('div', 'appt-note');
    if (this.refusal) {
      note.classList.add('bad');
      note.innerHTML = `${ico('warn')}<span>${esc(this.refusal)}</span>`;
    } else if (need) {
      note.textContent = need;
    } else {
      // Warn, never refuse, where the council's own call outranks this one.
      const clash = this.minute !== null ? this.clashes(this.minute) : [];
      const councillors = this.picked.filter((c) => this.invitees?.find((i) => i.id === c)?.councillor);
      const sits = clash.find((r) => r.kind === 'council' || r.kind === 'moot');
      if (sits && councillors.length) {
        note.classList.add('warn');
        note.innerHTML = `${ico('warn')}<span>${sits.kind === 'moot' ? 'The moot' : 'The council'} sits at this hour — `
          + 'councillors asked will be sent for by the council first.</span>';
      } else if (sits) {
        note.classList.add('warn');
        note.innerHTML = `${ico('warn')}<span>${sits.kind === 'moot' ? 'The moot' : 'The council'} sits at this hour.</span>`;
      } else if (this.minute !== null && this.minute + this.duration > this.sun().bedtime) {
        note.classList.add('warn');
        note.innerHTML = `${ico('moon')}<span>It runs past the household’s bedtime.</span>`;
      } else {
        const obey = this.picked.filter((c) => this.invitees?.find((i) => i.id === c)?.obeys).length;
        note.textContent = obey === this.picked.length
          ? 'Those bound to you will come at your word.'
          : 'Each will send word whether they will come.';
      }
    }
    const acts = el('div', 'appt-acts');
    const cancel = btn('fo-btn appt-cancel', 'Not now');
    cancel.addEventListener('click', () => this.close());
    const send = btn('fo-btn fo-btn-gold appt-go',
      `${ico(this.door === 'desk' ? 'letter' : 'page')}${this.sending ? 'Sending…'
        : this.door === 'desk' ? 'Send the invitations' : 'Send your page'}`);
    send.disabled = !!need || this.sending;
    send.title = need ?? (this.door === 'desk' ? 'Seal the invitations and send them' : 'Your page goes with the asks');
    send.addEventListener('click', () => void this.submit());
    acts.append(cancel, send);
    host.replaceChildren(el('div', 'appt-sumcol', ''), acts);
    (host.firstChild as HTMLElement).append(sum, note);
  }

  private paintSent(host: HTMLElement, a: AppointmentCreated): void {
    const col = el('div', 'appt-sumcol appt-sent');
    col.appendChild(el('div', 'appt-sum', '<b>The asks are sent.</b>'));
    for (const w of a.warnings) {
      col.appendChild(el('div', 'appt-note warn', `${ico('warn')}<span>${esc(w.message)}</span>`));
    }
    const acts = el('div', 'appt-acts');
    const done = btn('fo-btn appt-cancel', 'Close');
    done.addEventListener('click', () => this.close());
    const see = btn('fo-btn fo-btn-gold appt-go', `${ico('scroll')}See it in the calendar`);
    see.addEventListener('click', () => this.toCalendar(a.date));
    acts.append(done, see);
    host.replaceChildren(col, acts);
  }

  private async submit(): Promise<void> {
    const api = this.api;
    if (!api || this.sending || this.missing() || !this.dayIso || this.minute === null || !this.venueId) return;
    this.sending = true;
    this.refusal = null;
    this.paintFoot();
    const mine = this.seq.open;
    try {
      const a = await api.appointmentCreate({
        invitees: [...this.picked],
        venue_id: this.venueId,
        date: this.dayIso,
        minute: this.minute,
        duration_min: this.duration,
        purpose: this.purpose.trim(),
        door: this.door,
      });
      if (mine !== this.seq.open || !this.isOpen) return;
      this.sending = false;
      window.dispatchEvent(new CustomEvent('sovereign:calendar-changed'));
      if (a.warnings?.length) {
        // The warnings are worth a read before the page turns.
        this.sent = a;
        this.paintFoot();
        return;
      }
      this.toCalendar(a.date);
    } catch (err) {
      if (mine !== this.seq.open || !this.isOpen) return;
      this.sending = false;
      const r = appointmentRefusal(err);
      this.refusal = r?.message ?? 'Your page could not be sent just now.';
      if (r?.reason === 'bad_invitee' || r?.reason === 'bad_venue') void this.load();
      this.paintFoot();
    }
  }

  /** Close, and turn the calendar to the meeting's day. */
  private toCalendar(iso: string): void {
    this.close();
    CalendarSheet.instance?.open({ day: iso });
  }
}
