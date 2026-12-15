import type { BackendAPI, LootItem } from '../net/BackendAPI';
import { iconSvg } from './icons';
import { zFloat, type ZHandle } from './zorder';

/**
 * SEARCHING THE DEAD (Epic B) — what lies on a body, and a Take for each.
 *
 * The server's list (arms.loot_list) already leaves out the garments no body
 * is stripped of (the catalogue's `essential`), so everything here may be
 * taken; a Take is POST /api/body/{cid}/take, and the list is re-read after
 * it (the server is the ledger: a thing another hand took first is simply no
 * longer there). Looting is a deed the world can judge — `looted_dead` — so
 * the window says nothing about it; the people in the room saw what they saw.
 *
 * Mounted in #ui (the UI scale's zoom reaches it); px and var(--vw) sizes.
 */
export class BodySearch {
  private readonly root: HTMLElement;
  private readonly title: HTMLElement;
  private readonly list: HTMLElement;
  private readonly note: HTMLElement;
  private readonly z: ZHandle;
  private api: BackendAPI | null = null;
  private push: (text: string) => void = () => undefined;
  private onTaken: () => void = () => undefined;
  private cid: string | null = null;
  private busy = false;

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'body-search fo-frame';
    this.root.style.display = 'none';
    this.root.setAttribute('role', 'dialog');
    this.root.innerHTML =
      '<div class="bs-head">' +
      `<span class="bs-ico">${iconSvg('hand')}</span>` +
      '<span class="bs-title"></span>' +
      '</div>' +
      `<div class="fo-div"><span class="fo-ico">${iconSvg('lozenge')}</span></div>` +
      '<div class="bs-list"></div>' +
      '<div class="bs-note"></div>' +
      '<button type="button" class="bs-close fs-chip">Leave them be</button>';
    parent.appendChild(this.root);
    this.title = this.root.querySelector('.bs-title') as HTMLElement;
    this.list = this.root.querySelector('.bs-list') as HTMLElement;
    this.note = this.root.querySelector('.bs-note') as HTMLElement;
    this.z = zFloat(this.root);
    (this.root.querySelector('.bs-close') as HTMLButtonElement)
      .addEventListener('click', () => this.close());
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && this.isOpen && !document.body.classList.contains('map-overlay-open')) {
        e.stopPropagation();
        this.close();
      }
    }, { capture: true });
  }

  connect(api: BackendAPI, push: (text: string) => void, onTaken: () => void): void {
    this.api = api;
    this.push = push;
    this.onTaken = onTaken;
  }

  get isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  /** Search the body of `cid` (`name` as the room names it). */
  open(cid: string, name: string): void {
    this.cid = cid;
    this.title.textContent = `The body of ${name}`;
    this.note.textContent = '';
    this.list.replaceChildren();
    this.root.style.display = '';
    this.z.raise();
    void this.load();
  }

  close(): void {
    this.root.style.display = 'none';
    this.cid = null;
  }

  private async load(): Promise<void> {
    const api = this.api;
    const cid = this.cid;
    if (!api || !cid) return;
    let items: LootItem[] = [];
    try {
      items = await api.bodyLoot(cid);
    } catch (err) {
      console.error('[body] loot list failed:', err);
      this.note.textContent = 'You cannot get at them.';
      return;
    }
    if (this.cid !== cid) return; // closed or another body opened meanwhile
    this.render(items ?? []);
  }

  private render(items: LootItem[]): void {
    this.list.replaceChildren();
    if (!items.length) {
      this.note.textContent = 'Nothing worth the taking.';
      return;
    }
    this.note.textContent = '';
    for (const it of items) {
      const row = document.createElement('div');
      row.className = 'bs-row';
      const nm = document.createElement('span');
      nm.className = 'bs-name';
      nm.textContent = it.name || 'Something';
      const meta = document.createElement('span');
      meta.className = 'bs-meta';
      meta.textContent = it.worn ? 'worn' : it.kind === 'garment' ? 'carried' : '';
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'fs-chip';
      b.textContent = 'Take';
      b.addEventListener('click', () => void this.take(it, b));
      row.append(nm, meta, b);
      this.list.appendChild(row);
    }
  }

  private async take(it: LootItem, btn: HTMLButtonElement): Promise<void> {
    const api = this.api;
    const cid = this.cid;
    if (!api || !cid || this.busy) return;
    this.busy = true;
    btn.disabled = true;
    try {
      const r = await api.bodyTake(cid, [it.item_id || it.id]);
      if (r.ok && (r.taken?.length ?? 0) > 0) {
        this.push(`(You take ${lowerFirst(it.name || 'it')}.)`);
        this.onTaken();
      } else {
        this.push(takeRefusal(r.reason));
      }
    } catch (err) {
      console.error('[body] take failed:', err);
      this.push('(Your hand stays itself.)');
    } finally {
      this.busy = false;
    }
    if (this.cid === cid) await this.load();
  }
}

function lowerFirst(s: string): string {
  return /^[A-Z][a-z]/.test(s) ? `${s.charAt(0).toLowerCase()}${s.slice(1)}` : s;
}

function takeRefusal(reason: string | undefined): string {
  switch (reason) {
    case 'no_items':
    case 'not_owned': return '(It is no longer there.)';
    case 'essential': return '(You will not strip the dead bare.)';
    case 'buried': return '(They are buried.)';
    case 'no_lies_in':
    case 'not_lying_here': return '(The body is no longer here.)';
    case 'invalid_target':
    case 'invalid_body': return '(Not that.)';
    default: return reason ? `(${reason.replace(/_/g, ' ')}.)` : '(It is no longer there.)';
  }
}
