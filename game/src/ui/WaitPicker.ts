/**
 * Modern Folio Wait duration picker (1–59m, 1–23h + vampire nightfall) and
 * Sleep-until-morning confirmation sheet (bug 162849), mounted in `#ui`.
 */
import { sunTimes } from '../core/sun';
import { worldDateKey, worldMinute } from '../core/timeBus';
import { iconSvg } from './icons';
import { zFloat, type ZHandle } from './zorder';

const CORNERS =
  `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
  `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>`;

const fmtClock = (minute: number): string => {
  const m = ((Math.round(minute) % 1440) + 1440) % 1440;
  const h = Math.floor(m / 60);
  return `${h % 12 || 12}:${String(m % 60).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`;
};

const fmtSpan = (mins: number): string => {
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return !h ? `${m} min` : m ? `${h}h ${m}m` : `${h} hour${h === 1 ? '' : 's'}`;
};

const mk = <K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
};

export class WaitPicker {
  private readonly el: HTMLElement;
  private readonly z: ZHandle;
  private onCancel: (() => void) | null = null;

  constructor(parent: HTMLElement) {
    this.el = mk('div', 'wait-sheet rest-pop fo-frame');
    this.el.style.display = 'none';
    parent.appendChild(this.el);
    this.z = zFloat(this.el);
    window.addEventListener('pointerdown', (e) => { if (this.isOpen && !this.el.contains(e.target as Node)) this.close(); }, true);
    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && this.isOpen) { e.stopImmediatePropagation(); this.close(); }
    }, true);
  }

  get isOpen(): boolean { return this.el.style.display !== 'none'; }

  open(mode: 'minutes' | 'hours', onConfirm: (minutes: number) => void, opts: { vampire?: boolean; nowMinute?: number } = {}): void {
    this.close();
    const isMin = mode === 'minutes';
    const max = isMin ? 59 : 23;
    const mul = isMin ? 1 : 60;
    const presets = isMin ? [5, 15, 30, 45] : [1, 2, 4, 6, 12];
    let val = isMin ? 15 : 1;
    const nowMin = opts.nowMinute ?? worldMinute() ?? 480;

    this.el.innerHTML = CORNERS;
    this.el.appendChild(mk('div', 'rp-title', isMin ? 'Wait minutes' : 'Wait hours'));

    const presetRow = mk('div', 'rp-opts wait-presets');
    const pBtns = presets.map((n) => {
      const b = mk('button', 'dlg-chip', isMin ? `${n}m` : `${n}h`);
      b.type = 'button';
      b.addEventListener('click', () => setVal(n));
      presetRow.appendChild(b);
      return { n, btn: b };
    });

    const ctrl = mk('div', 'wait-ctrl');
    const range = mk('input', 'wait-slider');
    range.type = 'range'; range.min = '1'; range.max = String(max);
    const num = mk('input', 'fo-input wait-num');
    num.type = 'number'; num.min = '1'; num.max = String(max);
    const unit = mk('span', 'wait-unit');
    const readout = mk('div', 'wait-readout');

    const go = (): void => { const mins = val * mul; this.close(); onConfirm(mins); };
    const syncReadout = (raw: number): void => {
      val = Math.max(1, Math.min(max, Math.round(raw || 1)));
      range.value = String(val);
      unit.textContent = isMin ? (val === 1 ? 'minute' : 'minutes') : (val === 1 ? 'hour' : 'hours');
      const target = nowMin + val * mul;
      readout.textContent = `Until ${fmtClock(target)}${target >= 1440 ? ' tomorrow' : ''}`;
      for (const p of pBtns) p.btn.classList.toggle('active', p.n === val);
    };
    const setVal = (raw: number): void => {
      syncReadout(raw);
      num.value = String(val);
    };
    range.addEventListener('input', () => setVal(Number(range.value)));
    num.addEventListener('input', () => {
      const s = num.value.trim();
      if (!s) return;
      const n = Number(s);
      if (Number.isFinite(n) && n >= 1) syncReadout(n);
    });
    num.addEventListener('blur', () => setVal(Number(num.value)));
    num.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); setVal(Number(num.value)); go(); }
      else if (e.key !== 'Escape') e.stopPropagation();
    });
    ctrl.append(range, num, unit);
    this.el.append(presetRow, ctrl, readout);

    if (!isMin && opts.vampire) {
      const toDusk = Math.round(sunTimes(worldDateKey()).civil_dusk - nowMin);
      if (toDusk >= 10 && toDusk < 16 * 60) {
        const nb = mk('button', 'dlg-chip wait-nightfall', `Until nightfall (${fmtSpan(toDusk)})`);
        nb.type = 'button';
        nb.title = 'Wait indoors until civil dusk falls';
        nb.addEventListener('click', () => { this.close(); onConfirm(toDusk); });
        this.el.appendChild(nb);
      }
    }

    const foot = mk('div', 'wait-foot');
    const goBtn = mk('button', 'fo-btn fo-btn-gold', 'Wait'); goBtn.type = 'button'; goBtn.addEventListener('click', go);
    const cancelBtn = mk('button', 'fo-btn', 'Cancel'); cancelBtn.type = 'button'; cancelBtn.addEventListener('click', () => this.close());
    foot.append(goBtn, cancelBtn);
    this.el.appendChild(foot);

    setVal(val);
    this.el.style.display = '';
    this.z.raise();
    num.focus(); num.select();
  }

  confirmSleep(info: { roomName: string; wakeLabel: string; wakeMinute: number; nowMinute?: number }): Promise<boolean> {
    this.close();
    return new Promise<boolean>((resolve) => {
      let settled = false;
      const finish = (ok: boolean): void => {
        if (settled) return;
        settled = true;
        this.onCancel = null;
        this.el.style.display = 'none';
        resolve(ok);
      };
      this.onCancel = () => finish(false);
      let span = info.wakeMinute - (info.nowMinute ?? worldMinute() ?? 480);
      if (span <= 0) span += 1440;

      this.el.innerHTML = CORNERS;
      const foot = mk('div', 'wait-foot');
      const okBtn = mk('button', 'fo-btn fo-btn-gold', 'Sleep until morning'); okBtn.type = 'button'; okBtn.addEventListener('click', () => finish(true));
      const cancelBtn = mk('button', 'fo-btn', 'Cancel'); cancelBtn.type = 'button'; cancelBtn.addEventListener('click', () => finish(false));
      foot.append(okBtn, cancelBtn);
      this.el.append(
        mk('div', 'rp-title', 'Sleep until morning'),
        mk('div', 'rp-body', `Retire to ${info.roomName} until morning (${info.wakeLabel})?`),
        mk('div', 'wait-readout', `About ${fmtSpan(span)} — you will wake in ${info.roomName}.`),
        foot,
      );
      this.el.style.display = '';
      this.z.raise();
      okBtn.focus();
    });
  }

  close(): void {
    const cancel = this.onCancel;
    this.onCancel = null;
    this.el.style.display = 'none';
    cancel?.();
  }
}
