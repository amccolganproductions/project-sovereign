/**
 * Unified Royal Codex Folio (Layer 3, F1 / ?).
 *
 * API-compatible with `ControlsSheet` (`isOpen`, `open`, `close`, `toggle`)
 * combining Field Guide, Guided Tour, and Controls & Pitfalls in one folio.
 */
import {
  CODEX_CATEGORIES,
  PITFALL_ITEMS,
  TUTORIAL_CHAPTERS,
  TUTORIAL_STEPS,
  visibleCodexEntries,
  type CodexEntry,
  type CodexTab,
  type TutorialController,
  type TutorialSnapshot,
} from '../../core/tutorial';
import { renderControls } from '../ControlsSheet';
import {
  appendFolioCorners,
  createFolioDivider,
  foIconEl,
  mkBtn,
  mkEl,
  setRichText,
} from './TutorialHighlight';

export interface CodexOpenOptions {
  tab?: CodexTab;
  entryId?: string;
}

const TABS: ReadonlyArray<{ id: CodexTab; label: string }> = [
  { id: 'guide', label: 'Field Guide' },
  { id: 'tour', label: 'Guided Tour' },
  { id: 'controls', label: 'Controls & Pitfalls' },
];

export class CodexWindow {
  private veil: HTMLDivElement | null = null;
  private bodyHost: HTMLDivElement | null = null;
  private tabButtons = new Map<CodexTab, HTMLButtonElement>();
  private activeTab: CodexTab = 'guide';
  private activeCategory = 'all';
  private activeEntryId: string | null = null;
  private searchQuery = '';
  private resetAckUntil = 0;
  private resetAckTimer: number | null = null;
  private snap: TutorialSnapshot;

  // Live Field Guide DOM handles kept intact while typing in the search box
  private guideCatEl: HTMLDivElement | null = null;
  private guideListEl: HTMLDivElement | null = null;
  private guideReadEl: HTMLElement | null = null;

  private readonly onKeyDown = (e: KeyboardEvent): void => {
    const open = this.isOpen;
    if (open && e.key === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.close();
      return;
    }
    if (document.body.classList.contains('menu-open')) return;
    const t = e.target as HTMLElement | null;
    const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    const isHelp = e.key === 'F1' || (e.key === '?' && !typing);
    if (isHelp && !e.ctrlKey && !e.altKey && !e.metaKey) {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.toggle();
      return;
    }
    if (open && !typing) e.stopImmediatePropagation();
  };

  constructor(
    private readonly parent: HTMLElement,
    private readonly controller: TutorialController,
  ) {
    this.snap = controller.snapshot;
    window.addEventListener('keydown', this.onKeyDown, true);
  }

  get isOpen(): boolean {
    return this.veil !== null;
  }

  toggle(): void {
    if (this.isOpen) this.close();
    else this.open();
  }

  open(opts?: CodexOpenOptions): void {
    this.controller.refreshContextFlags();
    this.snap = this.controller.snapshot;
    if (opts?.tab) this.activeTab = opts.tab;
    if (opts?.entryId) {
      this.activeTab = opts.tab ?? 'guide';
      this.activeEntryId = opts.entryId;
      this.activeCategory = 'all';
      this.searchQuery = '';
    }
    if (!this.veil) {
      this.veil = this.buildShell();
      this.parent.appendChild(this.veil);
      document.body.classList.add('controls-open', 'codex-open');
    }
    this.syncTabButtons();
    this.renderActiveTab();
  }

  close(): void {
    if (this.resetAckTimer !== null) {
      window.clearTimeout(this.resetAckTimer);
      this.resetAckTimer = null;
    }
    this.veil?.remove();
    this.veil = null;
    this.bodyHost = null;
    this.guideCatEl = null;
    this.guideListEl = null;
    this.guideReadEl = null;
    this.tabButtons.clear();
    document.body.classList.remove('controls-open', 'codex-open');
  }

  update(snap: TutorialSnapshot): void {
    const prevFlags = this.snap.contextFlags;
    this.snap = snap;
    if (!this.isOpen) return;
    if (this.activeTab === 'tour') {
      this.renderActiveTab();
    } else if (
      this.activeTab === 'guide' &&
      (prevFlags.isVampire !== snap.contextFlags.isVampire ||
        prevFlags.hasWitchcraft !== snap.contextFlags.hasWitchcraft)
    ) {
      this.refreshGuideListAndPane();
    }
  }

  destroy(): void {
    window.removeEventListener('keydown', this.onKeyDown, true);
    this.close();
  }

  private buildShell(): HTMLDivElement {
    const veil = mkEl('div', 'tut-codex-veil');
    const sheet = mkEl('div', 'tut-codex-sheet fo-frame');
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-label', 'The Royal Codex');
    appendFolioCorners(sheet);

    const closeBtn = mkBtn('cm-keys-close', '✕', () => this.close(), 'Close (Esc)');
    closeBtn.setAttribute('aria-label', 'Close');
    sheet.appendChild(closeBtn);

    const head = mkEl('header', 'tut-codex-head');
    const tabBar = mkEl('div', 'fo-cap tut-codex-tabs');
    tabBar.setAttribute('role', 'tablist');
    this.tabButtons.clear();
    for (const t of TABS) {
      const btn = mkBtn('fo-copt', t.label, () => {
        if (this.activeTab === t.id) return;
        this.activeTab = t.id;
        this.syncTabButtons();
        this.renderActiveTab();
      });
      btn.setAttribute('role', 'tab');
      this.tabButtons.set(t.id, btn);
      tabBar.appendChild(btn);
    }

    head.append(
      mkEl('div', 'fo-kicker', 'The Royal Codex'),
      createFolioDivider(),
      mkEl('div', 'fo-sub', 'Field guide, guided tour, keys & pitfalls'),
      tabBar,
    );

    const body = mkEl('div', 'tut-codex-body');
    this.bodyHost = body;
    sheet.append(head, body);
    veil.appendChild(sheet);
    veil.addEventListener('pointerdown', (e) => {
      if (e.target === veil) this.close();
    });
    return veil;
  }

  private syncTabButtons(): void {
    for (const [id, btn] of this.tabButtons) {
      const on = id === this.activeTab;
      btn.classList.toggle('on', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    }
  }

  private renderActiveTab(): void {
    if (!this.bodyHost) return;
    this.bodyHost.textContent = '';
    this.guideCatEl = null;
    this.guideListEl = null;
    this.guideReadEl = null;
    if (this.activeTab === 'guide') this.renderGuideTab(this.bodyHost);
    else if (this.activeTab === 'tour') this.renderTourTab(this.bodyHost);
    else this.renderControlsTab(this.bodyHost);
  }

  private renderGuideTab(host: HTMLElement): void {
    const grid = mkEl('div', 'tut-guide-grid');
    const rail = mkEl('div', 'tut-guide-rail');

    const search = mkEl('input', 'tut-codex-search');
    search.type = 'search';
    search.placeholder = 'Search the Codex…';
    search.setAttribute('aria-label', 'Search the Codex');
    search.value = this.searchQuery;
    search.addEventListener('input', () => {
      this.searchQuery = search.value;
      this.refreshGuideListAndPane();
    });

    this.guideCatEl = mkEl('div', 'tut-cat-list');
    this.guideListEl = mkEl('div', 'tut-entry-list');
    this.guideReadEl = mkEl('article', 'tut-guide-read');
    rail.append(search, this.guideCatEl, this.guideListEl);
    grid.append(rail, this.guideReadEl);
    host.appendChild(grid);
    this.refreshGuideListAndPane();
  }

  private filterEntries(all: readonly CodexEntry[]): CodexEntry[] {
    const q = this.searchQuery.trim().toLowerCase();
    return all.filter((e) => {
      if (this.activeCategory !== 'all' && e.categoryId !== this.activeCategory) return false;
      if (!q) return true;
      return (
        e.title.toLowerCase().includes(q) ||
        e.summary.toLowerCase().includes(q) ||
        e.keywords.some((k) => k.toLowerCase().includes(q)) ||
        e.sections.some(
          (s) =>
            (s.heading?.toLowerCase().includes(q) ?? false) ||
            s.body.some((p) => p.toLowerCase().includes(q)),
        )
      );
    });
  }

  private refreshGuideListAndPane(): void {
    if (!this.guideCatEl || !this.guideListEl || !this.guideReadEl) return;
    const allVisible = visibleCodexEntries(this.snap.contextFlags);

    this.guideCatEl.textContent = '';
    const addCat = (id: string, title: string, icon?: string): void => {
      const b = mkEl('button', this.activeCategory === id ? 'tut-cat-chip on' : 'tut-cat-chip');
      b.type = 'button';
      if (icon) b.appendChild(foIconEl(icon));
      b.appendChild(mkEl('span', '', title));
      b.addEventListener('click', () => {
        this.activeCategory = id;
        this.refreshGuideListAndPane();
      });
      this.guideCatEl!.appendChild(b);
    };
    addCat('all', 'All');
    for (const cat of CODEX_CATEGORIES) {
      if (allVisible.some((e) => e.categoryId === cat.id)) addCat(cat.id, cat.title, cat.icon);
    }

    const filtered = this.filterEntries(allVisible);
    if (!filtered.some((e) => e.id === this.activeEntryId)) {
      this.activeEntryId = filtered[0]?.id ?? null;
    }

    this.guideListEl.textContent = '';
    if (filtered.length === 0) {
      this.guideListEl.appendChild(mkEl('div', 'tut-empty', 'No articles match that search.'));
    } else {
      for (const entry of filtered) {
        const cls = entry.id === this.activeEntryId ? 'tut-entry-btn on' : 'tut-entry-btn';
        this.guideListEl.appendChild(
          mkBtn(cls, entry.title, () => {
            this.activeEntryId = entry.id;
            this.refreshGuideListAndPane();
            if (this.guideReadEl) this.guideReadEl.scrollTop = 0;
          }),
        );
      }
    }

    this.renderArticle(
      this.guideReadEl,
      filtered.find((e) => e.id === this.activeEntryId) ?? null,
    );
  }

  private renderArticle(pane: HTMLElement, entry: CodexEntry | null): void {
    pane.textContent = '';
    if (!entry) {
      pane.appendChild(mkEl('div', 'tut-empty', 'Choose an article from the margin to read it.'));
      return;
    }
    const summary = mkEl('p', 'tut-art-summary');
    setRichText(summary, entry.summary);
    pane.append(mkEl('h2', 'tut-art-title', entry.title), summary, createFolioDivider());

    for (const sec of entry.sections) {
      const wrap = mkEl('section', 'tut-art-sec');
      if (sec.heading) wrap.appendChild(mkEl('h4', '', sec.heading));
      for (const line of sec.body) {
        const p = mkEl('p');
        setRichText(p, line);
        wrap.appendChild(p);
      }
      pane.appendChild(wrap);
    }
  }

  private renderTourTab(host: HTMLElement): void {
    const scroll = mkEl('div', 'tut-codex-scroll');
    const doneSet = new Set(this.snap.completedSteps);
    const total = Math.max(1, TUTORIAL_STEPS.length);

    const bar = mkEl('div', 'tut-tour-bar');
    const left = mkEl('div');
    const statusText =
      this.snap.mode === 'tour' && this.snap.currentStep
        ? `Tour in Progress · Step ${this.snap.stepIndex + 1} / ${total}`
        : `Guided Tour · ${doneSet.size} of ${total} Steps Completed`;
    left.append(
      mkEl('div', 'tut-tour-status', statusText),
      mkEl('div', 'tut-tour-sub', 'Start or replay any chapter below at any time.'),
    );

    const prefs = mkEl('div', 'tut-tour-prefs');
    const compassOn = this.snap.mode === 'compass';
    prefs.append(
      mkBtn(
        compassOn ? 'fo-btn fo-btn-gold' : 'fo-btn',
        compassOn ? 'Compass: On' : 'Show Compass',
        () => (this.snap.mode === 'compass' ? this.controller.dismissCompass() : this.controller.endTour(true)),
      ),
      mkBtn(
        this.snap.tipsEnabled ? 'fo-btn fo-btn-gold' : 'fo-btn',
        this.snap.tipsEnabled ? 'First-Time Tips: On' : 'First-Time Tips: Off',
        () => this.controller.setTipsEnabled(!this.snap.tipsEnabled),
      ),
      mkBtn(
        'fo-btn',
        Date.now() < this.resetAckUntil ? 'Tips Reset ✓' : 'Reset Seen Tips',
        () => {
          this.resetAckUntil = Date.now() + 1800;
          this.controller.resetAllTips();
          if (this.resetAckTimer !== null) window.clearTimeout(this.resetAckTimer);
          this.resetAckTimer = window.setTimeout(() => {
            this.resetAckUntil = 0;
            if (this.isOpen && this.activeTab === 'tour') this.renderActiveTab();
          }, 1850);
          if (this.isOpen && this.activeTab === 'tour') this.renderActiveTab();
        },
      ),
    );
    bar.append(left, prefs);
    scroll.appendChild(bar);

    const grid = mkEl('div', 'tut-chapter-list');
    for (const ch of TUTORIAL_CHAPTERS) {
      const chSteps = TUTORIAL_STEPS.filter((s) => s.chapterId === ch.id);
      const chDone = chSteps.filter((s) => doneSet.has(s.id)).length;
      const isCurrent = this.snap.mode === 'tour' && this.snap.currentChapter?.id === ch.id;

      const card = mkEl('div', isCurrent ? 'tut-chapter-card active' : 'tut-chapter-card');
      const chHead = mkEl('div', 'tut-chapter-head');
      chHead.append(
        mkEl('div', 'tut-chapter-name', `Ch. ${ch.roman} · ${ch.title}`),
        mkEl('span', 'tut-chapter-prog', `${chDone} / ${chSteps.length}`),
      );
      const label = isCurrent
        ? 'Resume Chapter'
        : chDone >= chSteps.length && chSteps.length > 0
          ? 'Replay Chapter'
          : 'Start Chapter';
      card.append(
        chHead,
        mkEl('p', 'tut-chapter-desc', ch.summary),
        mkBtn(isCurrent ? 'fo-btn fo-btn-gold' : 'fo-btn', label, () => {
          if (isCurrent) this.controller.setCollapsed(false);
          else this.controller.startTour(ch.id);
          this.close();
        }),
      );
      grid.appendChild(card);
    }

    scroll.appendChild(grid);
    host.appendChild(scroll);
  }

  private renderControlsTab(host: HTMLElement): void {
    const scroll = mkEl('div', 'tut-codex-scroll');
    scroll.appendChild(renderControls());

    const pitfalls = mkEl('section', 'tut-pitfalls');
    pitfalls.appendChild(mkEl('h3', 'tut-pitfalls-head', 'Things People Trip Over'));
    const grid = mkEl('div', 'tut-pitfall-grid');
    for (const item of PITFALL_ITEMS) {
      const card = mkEl('div', 'tut-pitfall-card');
      const q = mkEl('div', 'tut-pitfall-q');
      setRichText(q, item.problem);
      const a = mkEl('div', 'tut-pitfall-a');
      setRichText(a, item.answer);
      card.append(q, a);
      grid.appendChild(card);
    }
    pitfalls.appendChild(grid);
    scroll.appendChild(pitfalls);
    host.appendChild(scroll);
  }
}
