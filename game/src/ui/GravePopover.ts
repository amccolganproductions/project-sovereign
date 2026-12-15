import type { BackendAPI, GraveEntry } from '../net/BackendAPI';
import type { UIOverlay } from './UIOverlay';

export interface GravePopoverOpts { nodeId?: string; title?: string; graves?: GraveEntry[]; focusCid?: string; }

let activeBackdrop: HTMLDivElement | null = null;
let onEsc: ((e: KeyboardEvent) => void) | null = null;
export function closeGravePopover(): void {
  if (onEsc) { window.removeEventListener('keydown', onEsc); onEsc = null; }
  if (activeBackdrop) { activeBackdrop.remove(); activeBackdrop = null; }
}
const el = <K extends keyof HTMLElementTagNameMap>(tag: K, css: string, txt?: string): HTMLElementTagNameMap[K] => {
  const n = document.createElement(tag); if (css) n.style.cssText = css; if (txt !== undefined) n.textContent = txt; return n;
};
export function openGravePopover(api: BackendAPI, ui: UIOverlay, opts: GravePopoverOpts): void {
  closeGravePopover();
  const root = document.getElementById('ui'); if (!root) return;
  const veil = el('div', 'position:fixed;inset:0;z-index:260;background:rgba(12,10,8,0.58);display:flex;align-items:center;justify-content:center;pointer-events:auto;');
  const box = el('div', 'width:430px;max-width:min(430px,calc(92 * var(--vw)));max-height:min(480px,calc(84 * var(--vh)));display:flex;flex-direction:column;background:#1c1814;border:1px solid #6b583e;color:#e7dcc7;box-shadow:0 12px 32px rgba(0,0,0,0.65);font-family:Georgia,serif;');
  const hdr = el('div', 'display:flex;align-items:center;justify-content:space-between;padding:10px 14px;border-bottom:1px solid #493c2b;background:#241e18;');
  hdr.appendChild(el('div', 'font-size:15px;font-weight:600;color:#e4c98f;', opts.title || 'Memorials & Graves'));
  const xBtn = el('button', 'background:none;border:1px solid #5c4b35;color:#d6c5a3;padding:2px 8px;cursor:pointer;font-size:13px;', 'Close');
  xBtn.addEventListener('click', closeGravePopover);
  const body = el('div', 'padding:10px 14px;overflow-y:auto;display:flex;flex-direction:column;gap:9px;');
  hdr.appendChild(xBtn); box.append(hdr, body); veil.appendChild(box);
  veil.addEventListener('click', (e) => { if (e.target === veil) closeGravePopover(); });
  onEsc = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); closeGravePopover(); } };
  window.addEventListener('keydown', onEsc); root.appendChild(veil); activeBackdrop = veil;
  const render = (list: GraveEntry[]): void => {
    body.replaceChildren();
    if (!list.length) { body.appendChild(el('div', 'font-style:italic;color:#a89b84;font-size:13px;', 'No souls lie recorded here.')); return; }
    for (const g of list) {
      const hi = g.cid === opts.focusCid;
      const card = el('div', `padding:9px 11px;border:1px solid ${hi ? '#c6a25c' : '#3f3427'};background:${hi ? '#292219' : '#171310'};display:flex;flex-direction:column;gap:4px;`);
      card.appendChild(el('div', 'font-size:14px;font-weight:600;color:#f1e3c4;', g.name || 'Unknown soul'));
      const meta = [g.born && g.died ? `${g.born} – ${g.died}` : (g.died ? `Died ${g.died}` : ''), g.age != null ? `Age ${g.age}` : '', g.cause || ''].filter(Boolean).join(' · ');
      if (meta) card.appendChild(el('div', 'font-size:12px;color:#b2a286;', meta));
      if (g.epitaph) card.appendChild(el('div', 'font-size:12px;font-style:italic;color:#d4c3a3;', g.epitaph));
      const pray = el('button', 'align-self:flex-start;margin-top:4px;padding:4px 10px;background:#2f261b;border:1px solid #7c6443;color:#ecd9b3;font-size:12px;cursor:pointer;', 'Pray for their soul');
      pray.addEventListener('click', () => { pray.disabled = true; void api.prayAtGrave(g.cid).then((r) => { pray.textContent = r.already ? 'Already prayed today' : (r.ok ? 'Prayed' : 'Cannot pray'); ui.pushEvent(`(${r.line || (r.ok ? `You say a prayer for ${g.name}.` : (r.reason || 'You bow your head.'))})`); }).catch(() => { pray.disabled = false; ui.pushEvent('(Your prayer went unanswered.)'); }); });
      card.appendChild(pray); body.appendChild(card);
    }
  };
  if (opts.graves?.length) render(opts.graves);
  else { body.appendChild(el('div', 'font-size:12px;color:#a89b84;', 'Reading the carved stones…')); void api.graves(opts.nodeId).then((r) => { if (activeBackdrop === veil) render(r.graves ?? []); }).catch(() => { if (activeBackdrop === veil) render([]); }); }
}
