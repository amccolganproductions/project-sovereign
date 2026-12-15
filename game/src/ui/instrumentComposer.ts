import { LetterPanel } from './LetterPanel';
import { esc, ico } from './folioWindow';

/**
 * THE LETTER'S INSTRUMENT TAB (realm statecraft 2.3, Argon F10).
 *
 * An instrument is SENT through its own door, never ALSO as a letter: terms
 * of peace through the war card's priced-terms composer (statecraft
 * `peace_terms` / `offer_peace`), a declaration through the Military book's
 * declare composer (`/api/war/act declare`), an embassy, a spy or a resident
 * envoy through the Council window (`start_mission` / `post_envoy`). So this
 * tab never writes a page of its own: it lists what the lord may draw up, and
 * each choice opens THAT instrument's composer — one letter, not two. It
 * never calls `sendLetter`.
 *
 * What it lists comes from the Military book's own payload (his wars and his
 * lawful causes), so nothing is offered that the server would not take.
 *
 * WAVE 3 (3.4, Argon F14): a proposal of marriage, an offer of alliance and
 * a call to arms are drawn up on the Rulers window's Diplomacy leaf — this
 * tab is their launcher too (`rulers`), never a second composer. With no
 * house chosen the leaf opens on the lord's own realm and asks which.
 */

interface BookLite {
  wars?: { my_wars?: { war_id: string; demand_line?: string; ally?: boolean }[]; wars?: { id: string; line?: string }[] } | null;
  claims?: {
    causes?: { causes?: { cb: string; def_top: string; line?: string }[] } | { cb: string; def_top: string; line?: string }[] | null;
  } | null;
}

export interface InstrumentDoors {
  peace: (warId: string) => void;
  declare: (cb: string, top: string) => void;
  council: (o: { seat?: string; envoys?: boolean }) => void;
  /** The Rulers window's Diplomacy leaf, a form drawn up (wave 3). */
  rulers: (o: { form: 'match' | 'alliance' | 'call'; tid?: string; war?: string }) => void;
  closeLetters: () => void;
}

export function installInstrumentComposer(doors: InstrumentDoors): void {
  LetterPanel.instrumentComposer = (host, ctx) => {
    host.innerHTML = '<div class="lw-wait">The clerk lays out the instruments…</div>';
    const ctl = new AbortController();
    const timer = window.setTimeout(() => ctl.abort(), 15_000);
    void fetch(`${ctx.api.base}/api/military/book`, { signal: ctl.signal })
      .then((r) => (r.ok ? (r.json() as Promise<BookLite>) : null))
      .catch((): null => null)
      .then((b) => {
        window.clearTimeout(timer);
        draw(host, b, doors);
      });
  };
}

function row(act: string, data: Record<string, string>, icon: string, name: string, role: string): string {
  const attrs = Object.entries(data)
    .map(([k, v]) => ` data-${k}="${esc(v)}"`)
    .join('');
  return (
    `<button type="button" class="lw-row lw-inst" data-inst-act="${esc(act)}"${attrs}>` +
    `<span class="lw-ri">${ico(icon)}</span>` +
    `<span class="lw-rn"><span class="lw-name">${esc(name)}</span><span class="lw-role">${esc(role)}</span></span></button>`
  );
}

function draw(host: HTMLElement, b: BookLite | null, doors: InstrumentDoors): void {
  // A war he fights as an ALLY is the leader's to end and to call allies
  // into (Realm Statecraft 3.2): only the wars he leads are his here.
  const wars = (b?.wars?.my_wars ?? []).filter((w) => !w.ally);
  const cards = b?.wars?.wars ?? [];
  const block = b?.claims?.causes ?? null;
  const causes = Array.isArray(block) ? block : block?.causes ?? [];
  let html = '<div class="lw-instlist">';
  html += `<div class="lw-h">${ico('scroll')}<span>Terms of peace</span></div>`;
  html += wars.length
    ? wars
        .map((w) => {
          const line = cards.find((c) => c.id === w.war_id)?.line ?? w.demand_line ?? 'A war of yours';
          return row('peace', { war: w.war_id }, 'scroll', 'Offer terms…', line);
        })
        .join('')
    : '<div class="lw-quiet">You lead no war to end.</div>';
  html += `<div class="lw-h">${ico('swords')}<span>A declaration of war</span></div>`;
  html += causes.length
    ? causes.map((c) => row('declare', { cb: c.cb, top: c.def_top }, 'swords', 'Declare…', c.line ?? 'A lawful cause')).join('')
    : '<div class="lw-quiet">You hold no lawful cause for war.</div>';
  html += `<div class="lw-h">${ico('house')}<span>Between the houses</span></div>`;
  html += row('rulers', { form: 'match' }, 'house', 'A proposal of marriage…', 'One of your house for one of theirs — by letter, or by your envoy');
  html += row('rulers', { form: 'alliance' }, 'hand', 'An offer of alliance…', 'To a house a marriage already binds to yours');
  html += wars.length
    ? row('rulers', { form: 'call' }, 'swords', 'A call to arms…', 'An ally, into a war of yours')
    : '<div class="lw-quiet">A call to arms needs a war of yours to call an ally into.</div>';
  html += `<div class="lw-h">${ico('council')}<span>The council’s matters</span></div>`;
  html += row('council', { seat: 'chancellor' }, 'scroll', 'Send an embassy…', 'Your chancellor, to a foreign court');
  html += row('council', { seat: 'spymaster' }, 'sneak', 'Set a spy…', 'Your spymaster, among a realm’s people');
  html += row('envoys', {}, 'post', 'Post a resident envoy…', 'A soul of your household, at a foreign court');
  html +=
    '<div class="lw-quiet lw-instnote">Each is drawn up and sealed in the book that concerns it; it rides by its own courier, never as a letter besides.</div>';
  html += '</div>';
  host.innerHTML = html;
  host.addEventListener('click', (e) => {
    const el = (e.target as HTMLElement | null)?.closest('[data-inst-act]') as HTMLElement | null;
    if (!el) return;
    const d = el.dataset;
    doors.closeLetters();
    if (d.instAct === 'peace' && d.war) doors.peace(d.war);
    else if (d.instAct === 'declare' && d.cb && d.top) doors.declare(d.cb, d.top);
    else if (d.instAct === 'council') doors.council({ seat: d.seat });
    else if (d.instAct === 'envoys') doors.council({ envoys: true });
    else if (d.instAct === 'rulers' && (d.form === 'match' || d.form === 'alliance' || d.form === 'call')) {
      doors.rulers({ form: d.form });
    }
  });
}
