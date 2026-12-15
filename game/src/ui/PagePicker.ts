import type { BackendAPI, CircleRow } from '../net/BackendAPI';
import { isNamedPerson, queryMatches, sortByLabel } from './listToolbar';
import { placeAtPointer } from './uiZoom';

/**
 * The page's errand picker (travel epic M5): "Send to fetch someone…" /
 * "Send with a word…". A compact person list (your court, then everyone
 * you know) in the right-click menu's visual grammar — this is a command,
 * not a screen. The word variant takes one spoken line first.
 */
export class PagePicker {
  private root: HTMLElement | null = null;
  private readonly onAway = (e: PointerEvent): void => {
    if (this.root && !this.root.contains(e.target as Node)) this.close();
  };
  private readonly onKey = (e: KeyboardEvent): void => {
    if (e.key === 'Escape') this.close();
  };

  open(
    api: BackendAPI,
    at: { x: number; y: number },
    mode: 'fetch' | 'word',
    onDone: (message: string | null) => void,
    /** Named souls already under this roof (the caller's room roster) —
     *  the commonest errand is for someone in the keep, and a fresh lord
     *  may know nobody in the wider circles yet. */
    local: { id: string; name: string }[] = [],
    /** The order was SPOKEN inside an open parley ("fetch me Godwin" — the
     *  page agreed and this menu opened on his word), rather than given by
     *  right-click outside one. Same command, same endpoint; the flag only
     *  tells the server the parley he is standing in is the thing sending
     *  him out of it, so his own membership must not read as busy. */
    opts: { inParley?: boolean } = {},
  ): void {
    this.close();
    const root = document.createElement('div');
    root.className = 'ctx-menu page-picker';
    this.root = root;

    const title = document.createElement('div');
    title.className = 'ctx-title';
    title.textContent = mode === 'fetch' ? 'Fetch whom?' : 'Carry word to whom?';
    root.appendChild(title);

    let input: HTMLInputElement | null = null;
    if (mode === 'word') {
      input = document.createElement('input');
      input.className = 'pp-input';
      input.placeholder = 'The words they are to carry…';
      input.maxLength = 220;
      root.appendChild(input);
    }

    const list = document.createElement('div');
    list.className = 'pp-list';
    const loading = document.createElement('div');
    loading.className = 'pp-empty';
    loading.textContent = 'Calling the names to mind…';
    list.appendChild(loading);
    root.appendChild(list);

    // Inside #ui, like every other menu: #ui carries the user's UI scale as
    // zoom, and a box hung off the body drew at 100% whatever the setting.
    // placeAtPointer turns the pointer's screen pixels into that zoomed box's.
    (document.getElementById('ui') ?? document.body).appendChild(root);
    placeAtPointer(root, at.x, at.y, { width: 248, height: 380 });
    window.addEventListener('pointerdown', this.onAway, true);
    window.addEventListener('keydown', this.onKey, true);
    input?.focus();

    void (async () => {
      let court: CircleRow[] = [];
      let known: CircleRow[] = [];
      // bf1107 D-SERV-4 ("Fetch shows people who are not present in the
      // castle"): both errands run on the fort roster the lord stands in
      // (errand_engine._validate_target refuses anyone else as 'not_here'),
      // so the circles' names are kept only for souls on it. An older server
      // without the read (null): the list as it was.
      let here: Set<string> | null = null;
      try {
        [court, known, here] = await Promise.all([
          api.playerCircle('court').then((r) => r.rows),
          api.playerCircle('known').then((r) => r.rows),
          api.playerFortPresent().then((r) => new Set(r.ids ?? []), () => null),
        ]);
      } catch {
        /* an empty list still renders honestly below */
      }
      if (here) {
        const inFort = here;
        court = court.filter((r) => inFort.has(r.id));
        known = known.filter((r) => inFort.has(r.id));
      }
      if (this.root !== root) return; // closed while loading
      list.replaceChildren();
      const seen = new Set<string>();
      const entries: { name: string; group: string; btn: HTMLButtonElement }[] = [];
      const addGroup = (label: string, rows: Pick<CircleRow, 'id' | 'name' | 'deceased' | 'named'>[]): void => {
        const alive = sortByLabel(
          rows.filter((r) => !r.deceased && !seen.has(r.id) && isNamedPerson(r.name, r.named)),
          (r) => r.name,
        );
        if (alive.length === 0) return;
        for (const r of alive) {
          seen.add(r.id);
          const b = document.createElement('button');
          b.className = 'ctx-item';
          b.textContent = r.name;
          b.addEventListener('click', () => {
            const line = input?.value.trim() ?? '';
            if (mode === 'word' && !line) {
              input?.focus();
              input?.classList.add('pp-input-miss');
              return;
            }
            this.close();
            void (mode === 'fetch'
              ? api.errandFetch(r.id, { inParley: opts.inParley === true })
              : api.errandWord(r.id, line))
              .then((res) => {
                for (const ev of res.events ?? []) onDone(ev);
                for (const d of (res as { deeds?: { text: string }[] }).deeds ?? []) onDone(d.text);
                onDone(res.message);
              })
              .catch((err: Error & { detail?: { reason?: string } | string }) => {
                const reason =
                  typeof err.detail === 'object' && err.detail !== null ? err.detail.reason : null;
                onDone(
                  {
                    page_busy: '(Your page is already about an errand.)',
                    page_asleep: '(Your page is abed at this hour.)',
                    page_away: '(Your page is not at hand.)',
                    no_page: '(You keep no page.)',
                    not_here: `(${r.name} is not within these walls.)`,
                    target_away: `(${r.name} is away on the roads.)`,
                    bad_target: '(That errand makes no sense.)',
                    empty_line: '(Give the words first.)',
                  }[reason ?? ''] ?? '(The errand could not be given.)',
                );
              });
          });
          entries.push({ name: r.name, group: label, btn: b });
        }
      };
      addGroup('Under this roof', local);
      if (here) {
        const one = new Map<string, CircleRow>();
        for (const r of [...court, ...known]) if (!one.has(r.id)) one.set(r.id, r);
        addGroup('In the castle', [...one.values()]);
      } else {
        addGroup('Of the court', court);
        addGroup('Known to you', known);
      }
      if (entries.length === 0) {
        const none = document.createElement('div');
        none.className = 'pp-empty';
        none.textContent = 'You can put no name to anyone.';
        list.appendChild(none);
        return;
      }
      let query = '';
      let sortMode: 'group' | 'az' = 'group';
      const groupCount = new Set(entries.map((e) => e.group)).size;
      const paintList = (): void => {
        list.replaceChildren();
        const filtered = query.trim() ? entries.filter((e) => queryMatches(e.name.toLowerCase(), query)) : entries;
        if (!filtered.length) {
          list.innerHTML = '<div class="pp-empty">No match.</div>';
          return;
        }
        const shown = sortMode === 'az' && groupCount > 1 ? sortByLabel(filtered, (e) => e.name) : filtered;
        let cur = '';
        for (const e of shown) {
          if (sortMode === 'group' && e.group !== cur) {
            cur = e.group;
            const g = document.createElement('div');
            g.className = 'pp-group';
            g.textContent = cur;
            list.appendChild(g);
          }
          list.appendChild(e.btn);
        }
      };
      if (entries.length >= 8) {
        const bar = document.createElement('div');
        bar.className = 'pp-bar';
        bar.innerHTML = '<input type="search" class="pp-find" placeholder="Find a name…" aria-label="Find a name" spellcheck="false" autocomplete="off" />' +
          (groupCount > 1 ? '<div class="pp-sorts"><button type="button" class="pp-sort on" data-sort="group">By group</button><button type="button" class="pp-sort" data-sort="az">A–Z</button></div>' : '');
        const find = bar.querySelector<HTMLInputElement>('.pp-find')!;
        find.addEventListener('input', () => { query = find.value; paintList(); });
        find.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
        bar.querySelectorAll<HTMLButtonElement>('[data-sort]').forEach((b) => b.addEventListener('click', () => {
          sortMode = b.dataset.sort === 'az' ? 'az' : 'group';
          bar.querySelectorAll<HTMLButtonElement>('[data-sort]').forEach((x) => x.classList.toggle('on', x.dataset.sort === sortMode));
          paintList();
        }));
        root.insertBefore(bar, list);
      }
      paintList();
      placeAtPointer(root, at.x, at.y, { width: 248, height: 380 });
    })();
  }

  close(): void {
    this.root?.remove();
    this.root = null;
    window.removeEventListener('pointerdown', this.onAway, true);
    window.removeEventListener('keydown', this.onKey, true);
  }
}
