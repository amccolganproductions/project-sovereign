/**
 * Settings > Model — where the voices come from (docs/api_providers_plan.md,
 * user 2026-11-21: "a settings tab where a player can select between the local
 * models ... or selecting API").
 *
 * Three cards: On this computer (the local llama-server rows, moved here from
 * General unchanged), Claude (the player's own Anthropic key) and NanoGPT (the
 * player's own NanoGPT key; it also paints portraits). Under a cloud card: the
 * model list with its cost band, the key with a Check button, the session's
 * cost so far, and "How do I get a key?" — a short guide page with links that
 * open in the player's OWN browser (the game runs in an isolated Edge/Chrome
 * app window, so a plain link would open logged out behind it).
 *
 * Applying a DIFFERENT provider restarts the realm (the world-switch path), so
 * it asks first and says honestly that an open conversation will close; the
 * page then waits for a NEW backend process (boot_id) and reloads into the
 * world, exactly as restoring a save does (SavesScreen.restore).
 *
 * Keys never come back from the backend: the field shows only "...ab12".
 */
import { el, btn } from './dom';
import { reloadInto } from './MenuManager';
import type { MenuManager } from './MenuManager';
import { saveSettings } from '../../core/settings';
import type { LlmCheck, LlmCloudId, LlmModelRow, LlmProviderId, LlmState, ModelDownloadStatus } from '../../net/BackendAPI';

type Pick = LlmProviderId;

const CARD: Record<Pick, { title: string; sub: string }> = {
  local: { title: 'On this computer', sub: 'your graphics card runs the model — free, private, needs a strong card' },
  claude: { title: 'Claude', sub: "Anthropic's models over the internet, paid from your own credit" },
  nanogpt: { title: 'NanoGPT', sub: 'many models over the internet, one balance or a subscription — and portraits' },
};

/** Plain words for the bridge's failure reasons (cloud_bridge.py). */
export function reasonWords(reason: string, provider: string): string {
  const who = provider === 'claude' ? 'Claude' : provider === 'nanogpt' ? 'NanoGPT' : 'The model';
  switch (reason) {
    case 'bad_key':
      return `${who} does not accept this key — check it was copied whole.`;
    case 'no_credit':
      return `${who} says the balance is empty — top it up, then try again.`;
    case 'rate_limited':
      return `${who} is asking us to slow down — it will pass in a minute.`;
    case 'overloaded':
      return `${who} is overloaded just now — it usually passes quickly.`;
    case 'offline':
      return `${who} cannot be reached — is the internet connected?`;
    case 'model_gone':
      return `${who} no longer offers this model — pick another.`;
    case 'unconfigured':
      return 'no model is chosen yet — pick Claude or NanoGPT and add your key.';
    default:
      return `${who} did not answer.`;
  }
}

const BAND_WORDS: Record<string, string> = {
  $: 'cheap',
  $$: 'modest',
  $$$: 'dear',
  $$$$: 'very dear',
  '?': 'price unknown',
};

function rowLabel(r: LlmModelRow): string {
  return `${r.label} · ${r.band}`;
}

function rowHint(r: LlmModelRow, provider: LlmCloudId): string {
  const bits: string[] = [];
  bits.push(BAND_WORDS[r.band] ?? '');
  if (provider === 'nanogpt') bits.push(r.subscription ? 'covered by the NanoGPT subscription' : 'pay-as-you-go only');
  if (r.note) bits.push(r.note);
  if (r.warn) bits.push(r.warn);
  return bits.filter(Boolean).join(' — ');
}

const GIB = 1024 ** 3, MIB = 1024 ** 2;
const fmtSize = (b: number): string =>
  b <= 0 ? '' : b >= GIB ? `${(b / GIB).toFixed(1)} GB` : `${Math.max(1, Math.round(b / MIB))} MB`;
const fmtEta = (sec: number | null | undefined): string => {
  if (sec == null || !Number.isFinite(sec) || sec < 0) return '';
  const s = Math.round(sec), m = Math.floor(s / 60);
  return s < 60 ? `${s}s left` : m < 60 ? `${m}m ${s % 60}s left` : `${Math.floor(m / 60)}h ${m % 60}m left`;
};
const errDetail = (e: unknown, fallback: string): string => {
  const d = (e as { detail?: unknown } | null)?.detail;
  return typeof d === 'string' && d ? d : fallback;
};

export class ModelTab {
  private state: LlmState | null = null;
  /** The card shown (not yet applied). */
  private pick: Pick = 'local';
  /** The model chosen per cloud provider in this visit (not yet applied). */
  private model: { claude: string; nanogpt: string } = { claude: '', nanogpt: '' };
  private custom: LlmModelRow | null = null;
  private view: 'cards' | 'guide' = 'cards';
  private busy = false;
  /** A key pasted but not yet checked — Use saves it rather than ignoring it. */
  private typed: { claude: string; nanogpt: string } = { claude: '', nanogpt: '' };
  private localAdvOpen = false;
  private localAdvInit = false;
  private pendingLocalModel = '';
  private pollTimer: number | null = null;
  private dlEls: { title: HTMLElement; fill: HTMLElement; meta: HTMLElement } | null = null;

  private readonly root = el('div', 'mm-nav mm-settings-list mt-root');
  private readonly status = el('div', 'mm-btn-sub mt-status', '');

  constructor(
    private readonly mm: MenuManager,
    /** The local rows (GPU / tier / model), built by SettingsScreen so they keep their wiring. */
    private readonly localRows: () => HTMLElement[],
  ) {}

  build(): HTMLElement {
    this.root.append(el('div', 'mm-btn-sub', 'Reading the settings…'));
    void this.load();
    return this.root;
  }

  private async load(keepPick = false): Promise<void> {
    this.stopPoll();
    try {
      this.state = await this.mm.ctx.api.llmState();
    } catch {
      this.state = null;
    }
    const s = this.state;
    if (s) {
      const hasLocal = s.local_available || !!s.local_runtime_available;
      if (!keepPick) this.pick = s.provider === 'unconfigured' ? (hasLocal ? 'local' : 'nanogpt') : s.provider;
      this.model = { ...s.chosen_model };
      this.custom = s.custom_nanogpt;
      if (!this.localAdvInit) { this.localAdvOpen = !!s.custom_gguf; this.localAdvInit = true; }
      const dl = s.download;
      if (!this.pendingLocalModel && dl && (dl.state === 'downloading' || dl.state === 'done') && dl.model_id && dl.model_id !== '31b') {
        this.pendingLocalModel = dl.model_id;
      }
    }
    this.render();
    if (s?.download?.state === 'downloading') this.startPoll();
  }

  private render(): void {
    this.root.textContent = '';
    this.dlEls = null;
    const s = this.state;
    if (!s) {
      // The backend predates this tab or is not up: show the local rows as before.
      this.root.append(...this.localRows());
      return;
    }
    if (this.view === 'guide' && this.pick !== 'local') {
      this.root.append(this.guide(this.pick));
      return;
    }

    if (s.env_pinned) {
      this.root.append(
        el(
          'div',
          'mm-btn-sub mt-lead',
          'The launcher chooses the model on this install (it sets SOVEREIGN_LLM), so a change here would not stick. Start the game with the ordinary launcher to choose here.',
        ),
      );
    }
    if (s.boot_status === 'booting' && s.provider !== 'local') {
      this.root.append(el('div', 'mm-btn-sub mm-status-live', 'The voices are being changed — a moment…'));
    }
    if (s.provider === 'unconfigured') {
      this.root.append(
        el(
          'div',
          'mm-btn-sub mt-lead',
          s.local_runtime_available
            ? 'Download a local Gemma 4 model below (free, runs on your GPU), or pick Claude / NanoGPT and add your key.'
            : 'This edition talks to its people over the internet. Pick Claude or NanoGPT, add your key, and press Use.',
        ),
      );
    }

    const hasLocal = s.local_available || !!s.local_runtime_available;
    const cards = el('div', 'mt-cards');
    for (const p of ['local', 'claude', 'nanogpt'] as Pick[]) {
      const c = btn('mm-btn mt-card', CARD[p].title, CARD[p].sub);
      const off = p === 'local' && !hasLocal;
      if (off) {
        c.disabled = true;
        c.querySelector('.mm-btn-sub')!.textContent = 'not installed in this edition';
      } else if (p === 'local' && !s.local_available) {
        c.querySelector('.mm-btn-sub')!.textContent = 'download a free local Gemma 4 model below — runs on your graphics card';
      }
      c.classList.toggle('mt-card-on', this.pick === p);
      if (s.provider === p) c.append(el('span', 'mt-badge', 'in use'));
      c.addEventListener('click', () => {
        if (this.busy || off) return;
        this.pick = p;
        this.status.textContent = '';
        this.render();
      });
      cards.append(c);
    }
    this.root.append(cards);

    if (this.pick === 'local') {
      if (s.provider === 'local' && s.local_available) this.root.append(...this.localRows());
      else {
        this.root.append(
          el(
            'div',
            'mm-btn-sub',
            s.local_available
              ? 'Your graphics card runs the model. Its settings appear here once it is in use.'
              : 'No local model installed yet. Download one below (or pick a custom .gguf under Advanced), or choose Claude / NanoGPT.',
          ),
        );
      }
      if (s.local_models?.length) this.root.append(this.localModelsSection(s));
      if (hasLocal) this.root.append(this.localCustomSection(s));
    } else {
      this.root.append(...this.cloudRows(this.pick));
    }

    this.root.append(this.applyBar());
  }

  // ---- local model downloader & custom .gguf -------------------------------

  private localModelsSection(s: LlmState): HTMLElement {
    const sec = el('div', 'mt-local-sec');
    sec.append(el('div', 'mt-section-h', 'Local Models (Hugging Face)'));
    const dl = s.download;
    const activeDl = dl?.state === 'downloading';

    if (activeDl && dl) {
      const box = el('div', 'mt-dl-box');
      const top = el('div', 'mt-dl-top');
      const title = el('div', 'mt-dl-title', '');
      const cancel = btn('mm-btn mm-set-value', 'Cancel');
      cancel.addEventListener('click', () => {
        this.stopPoll();
        cancel.disabled = true;
        this.status.textContent = 'Cancelling download…';
        void this.mm.ctx.api.cancelModelDownload().then(() => this.load(true)).catch(() => {
          cancel.disabled = false;
          this.status.textContent = 'Could not cancel download.';
          this.startPoll();
        });
      });
      top.append(title, cancel);
      const bar = el('div', 'mt-dl-bar'), fill = el('div', 'mt-dl-fill');
      bar.append(fill);
      const meta = el('div', 'mt-dl-meta', '');
      box.append(top, bar, meta);
      sec.append(box);
      this.dlEls = { title, fill, meta };
      this.paintDlProgress(dl);
    } else if (dl?.state === 'error' && dl.error) {
      sec.append(el('div', 'mm-btn-sub mt-dl-err', `Download failed: ${dl.error} — click Download to resume.`));
    } else if (dl?.state === 'cancelled') {
      sec.append(el('div', 'mm-btn-sub', 'Download cancelled — partial file kept; click Download to resume.'));
    }

    for (const m of s.local_models ?? []) {
      const row = el('div', 'mm-row mm-set-row mt-dl-row');
      const text = el('div', 'mm-set-text');
      const sub = [m.vram_hint, fmtSize(m.size_bytes), m.note].filter(Boolean).join(' · ');
      text.append(el('div', 'mm-set-label', m.label), el('div', 'mm-btn-sub', sub));
      if (m.installed) {
        row.append(text, el('span', 'mt-installed', 'Installed ✓'));
      } else {
        const b = btn('mm-btn mm-set-value', activeDl && dl?.model_id === m.id ? 'Downloading…' : 'Download');
        b.disabled = this.busy || activeDl;
        b.addEventListener('click', () => void this.beginDownload(m.id, b));
        row.append(text, b);
      }
      sec.append(row);
    }
    return sec;
  }

  private paintDlProgress(dl: ModelDownloadStatus): void {
    const els = this.dlEls;
    if (!els) return;
    const label = this.state?.local_models?.find((m) => m.id === dl.model_id)?.label ?? dl.model_id ?? 'model';
    els.title.textContent = dl.file_label ? `Downloading ${label} · ${dl.file_label}` : `Downloading ${label}…`;
    const pct = dl.total_bytes > 0 ? Math.min(100, Math.max(0, (dl.downloaded_bytes / dl.total_bytes) * 100)) : 0;
    els.fill.style.width = `${pct.toFixed(1)}%`;
    const bits = [`${pct.toFixed(1)}%`];
    if (dl.total_bytes > 0) bits.push(`${(dl.downloaded_bytes / GIB).toFixed(2)} / ${(dl.total_bytes / GIB).toFixed(2)} GB`);
    if (dl.speed_bps > 0) bits.push(`${(dl.speed_bps / MIB).toFixed(1)} MB/s`);
    const eta = fmtEta(dl.eta_s);
    if (eta) bits.push(eta);
    els.meta.textContent = bits.join(' · ');
  }

  private async beginDownload(modelId: string, b: HTMLButtonElement): Promise<void> {
    if (this.busy || !this.state) return;
    this.stopPoll();
    b.disabled = true;
    this.status.textContent = 'Starting download…';
    try {
      const res = await this.mm.ctx.api.startModelDownload(modelId);
      this.state.download = res.download;
      this.pendingLocalModel = modelId === '31b' ? '' : modelId;
      this.status.textContent = '';
      this.render();
      if (res.download.state === 'downloading') this.startPoll();
      else if (res.download.state === 'done') await this.load(true);
    } catch (e: unknown) {
      this.status.textContent = errDetail(e, 'Could not start download.');
      b.disabled = false;
    }
  }

  private stopPoll(): void {
    if (this.pollTimer !== null) { window.clearTimeout(this.pollTimer); this.pollTimer = null; }
  }

  private startPoll(): void {
    this.stopPoll();
    if (!this.root.isConnected) return;
    this.pollTimer = window.setTimeout(() => void this.pollTick(), 1000);
  }

  private async pollTick(): Promise<void> {
    this.pollTimer = null;
    if (!this.root.isConnected || !this.state) return;
    try {
      const res = await this.mm.ctx.api.modelDownloadStatus();
      if (!this.root.isConnected || !this.state) return;
      this.state.download = res.download;
      this.state.local_available = res.local_available;
      this.state.local_models = res.local_models;
      if (res.download.state === 'downloading') {
        if (this.pick === 'local' && this.dlEls) this.paintDlProgress(res.download);
        this.startPoll();
        return;
      }
      const dlModel = res.download.model_id;
      const done = res.download.state === 'done';
      await this.load(true);
      if (done && this.root.isConnected) {
        if (this.state?.provider === 'local' && this.state.boot_status === 'failed' && dlModel) {
          this.status.textContent = 'Model downloaded — starting local server (~30-60s)…';
          this.status.classList.add('mm-status-live');
          try {
            await this.mm.ctx.api.setDialogueModel(dlModel);
            if (dlModel === '26b' || dlModel === 'e4b') saveSettings({ dialogueModel: dlModel });
            if (this.root.isConnected) {
              await this.load(true);
              this.status.classList.remove('mm-status-live');
              this.status.textContent = 'Model downloaded and local server is ready.';
            }
          } catch {
            this.status.classList.remove('mm-status-live');
            this.status.textContent = 'Model downloaded — select it above or restart to start the local server.';
          }
        } else {
          this.status.textContent = 'Model downloaded and ready.';
        }
      }
    } catch {
      if (this.root.isConnected && this.state?.download?.state === 'downloading') this.startPoll();
    }
  }

  private localCustomSection(s: LlmState): HTMLElement {
    const wrap = el('div', 'mt-local-adv');
    const lbl = (open: boolean): string => `Advanced: Custom local model (.gguf) ${open ? '▾' : '▸'}`;
    const toggle = btn('mm-btn mm-set-value mt-local-adv-toggle', lbl(this.localAdvOpen));
    const panel = el('div', 'mt-local-adv-panel');
    panel.hidden = !this.localAdvOpen;
    toggle.addEventListener('click', () => {
      this.localAdvOpen = !this.localAdvOpen;
      panel.hidden = !this.localAdvOpen;
      toggle.querySelector('.mm-btn-label')!.textContent = lbl(this.localAdvOpen);
    });

    const warn = el(
      'div',
      'mt-local-warn',
      'Experimental — Sovereign is tuned for Gemma 4 with 24k context and structured JSON grammar. Other models or smaller quants may break dialogue formatting, run slowly, or need more VRAM.',
    );

    const input = el('input', 'mm-btn mt-key-input mt-gguf-input');
    input.type = 'text'; input.spellcheck = false;
    input.placeholder = 'filename.gguf or full path to .gguf';
    input.value = s.custom_gguf ?? '';
    input.addEventListener('keydown', (e) => e.stopPropagation());

    const ggufs = s.available_ggufs ?? [];
    const select = el('select', 'mm-btn mm-set-value mm-set-select mt-gguf-select');
    const blank = el('option', undefined, ggufs.length ? 'Pick a .gguf in backend/models/…' : 'No .gguf files found in backend/models/');
    blank.value = '';
    select.append(blank);
    for (const g of ggufs) {
      const o = el('option', undefined, `${g.name}${g.size_bytes ? ` (${fmtSize(g.size_bytes)})` : ''}`);
      o.value = g.name;
      select.append(o);
    }
    if (s.custom_gguf && ggufs.some((g) => g.name === s.custom_gguf)) select.value = s.custom_gguf;
    select.addEventListener('change', () => { if (select.value) input.value = select.value; });

    const msg = el('div', 'mm-btn-sub', s.custom_gguf ? `Active custom file: ${s.custom_gguf}` : '');
    const useBtn = btn('mm-btn mm-set-value', 'Use custom model');
    useBtn.disabled = this.busy;
    useBtn.addEventListener('click', () => void this.saveCustomGguf(input.value.trim(), useBtn, msg, false));

    const box = el('div', 'mt-key-box');
    box.append(input, useBtn);
    if (s.custom_gguf) {
      const clearBtn = btn('mm-btn mm-set-value', 'Clear');
      clearBtn.disabled = this.busy;
      clearBtn.addEventListener('click', () => void this.saveCustomGguf('', clearBtn, msg, true));
      box.append(clearBtn);
    }
    panel.append(warn, select, box, msg);
    wrap.append(toggle, panel);
    return wrap;
  }

  private async saveCustomGguf(path: string, b: HTMLButtonElement, msg: HTMLElement, clearing: boolean): Promise<void> {
    if (this.busy || !this.state) return;
    if (!path && !clearing) { msg.textContent = 'Pick a .gguf above or type a path first.'; return; }
    this.busy = true;
    b.disabled = true;
    msg.textContent = clearing ? 'Clearing custom model…' : 'Validating .gguf…';
    try {
      const wasLocal = this.state.provider === 'local';
      const res = await this.mm.ctx.api.setCustomGguf(path);
      if (clearing) {
        if (this.pendingLocalModel === 'custom') this.pendingLocalModel = '';
        if (wasLocal) {
          if (res.local_available) {
            if (res.was_active !== false) {
              const perf = await this.mm.ctx.api.getPerfMode().catch(() => null);
              const fallback =
                perf?.models?.find((m) => m.id === perf.model && m.available)?.id ??
                perf?.models?.find((m) => m.available)?.id ??
                this.state.local_models?.find((m) => m.installed)?.id ??
                '';
              if (fallback) {
                msg.textContent = 'Reloading local server with fallback model (~30-60s)…';
                msg.classList.add('mm-status-live');
                await this.mm.ctx.api.setDialogueModel(fallback);
                if (fallback === '26b' || fallback === 'e4b') saveSettings({ dialogueModel: fallback });
              }
            }
            this.busy = false;
            await this.load(true);
            this.status.textContent =
              res.was_active !== false ? 'Custom model cleared — local server reloaded.' : 'Custom model cleared.';
            return;
          }
          saveSettings({ dialogueModel: '26b' });
          this.busy = false;
          await this.load(true);
          this.status.textContent =
            'Custom model cleared — no local model remains (local server stopped). Download a local model above, pick another .gguf, or switch to Claude / NanoGPT.';
          return;
        }
        this.busy = false;
        await this.load(true);
        this.status.textContent = 'Custom model cleared.';
        return;
      }
      this.pendingLocalModel = 'custom';
      if (this.state.provider === 'local') {
        msg.textContent = 'Reloading local server with custom model (~30-60s)…';
        msg.classList.add('mm-status-live');
        await this.mm.ctx.api.setDialogueModel('custom');
        saveSettings({ dialogueModel: 'custom' });
        this.busy = false;
        await this.load(true);
        this.status.textContent = 'Custom local model is now active.';
        return;
      }
      this.busy = false;
      await this.load(true);
      this.status.textContent = 'Custom model saved — press Use On this computer below to switch.';
    } catch (e: unknown) {
      msg.classList.remove('mm-status-live');
      msg.textContent = errDetail(e, clearing ? 'Could not clear custom model.' : 'Could not use that .gguf path.');
      this.busy = false;
      b.disabled = false;
    }
  }

  // ---- a cloud card's rows -------------------------------------------------

  private cloudRows(p: LlmCloudId): HTMLElement[] {
    const s = this.state!;
    const rows: HTMLElement[] = [];

    // Model
    const list: LlmModelRow[] = [...s.models[p]];
    // Never twice: a custom id may name a curated model (an unlisted one, Argon).
    if (p === 'nanogpt' && this.custom && !list.some((r) => r.id === this.custom!.id)) list.push(this.custom);
    if (!list.some((r) => r.id === this.model[p]) && list.length) this.model[p] = list[0].id;
    const cur = list.find((r) => r.id === this.model[p]) ?? list[0];

    const mrow = el('div', 'mm-row mm-set-row');
    const mtext = el('div', 'mm-set-text');
    const mhint = el('div', 'mm-btn-sub', cur ? rowHint(cur, p) : '');
    mtext.append(el('div', 'mm-set-label', 'Model'), mhint);
    const select = el('select', 'mm-btn mm-set-value mm-set-select');
    for (const r of list) {
      const o = el('option', undefined, r.custom ? `Custom: ${rowLabel(r)}` : rowLabel(r));
      o.value = r.id;
      select.append(o);
    }
    if (cur) select.value = cur.id;
    select.addEventListener('change', () => {
      this.model[p] = select.value;
      const r = list.find((x) => x.id === select.value);
      mhint.textContent = r ? rowHint(r, p) : '';
      this.syncApply();
    });
    mrow.append(mtext, select);
    rows.push(mrow);

    // Key
    rows.push(this.keyRow(p));

    // NanoGPT: a custom model id, behind Advanced (user, 11-21).
    if (p === 'nanogpt') rows.push(this.customRow());

    // What this session has cost, when this provider is the one in use.
    if (s.provider === p && s.session_cost != null) {
      rows.push(
        el(
          'div',
          'mm-btn-sub mt-cost',
          `This session so far: about $${s.session_cost.toFixed(s.session_cost < 1 ? 3 : 2)} (an estimate — your ${CARD[p].title} account shows the real figure)`,
        ),
      );
    }
    if (p === 'nanogpt' && s.provider === 'nanogpt') rows.push(this.subLine());

    // The guide
    const g = btn('mm-btn mt-guide-btn', 'How do I get a key?');
    g.addEventListener('click', () => {
      this.view = 'guide';
      this.render();
    });
    rows.push(g);
    return rows;
  }

  private keyRow(p: LlmCloudId): HTMLElement {
    const s = this.state!;
    const row = el('div', 'mm-row mm-set-row mt-key');
    const text = el('div', 'mm-set-text');
    const hint = el(
      'div',
      'mm-btn-sub',
      s.key_hint[p] ? `a key is saved (${s.key_hint[p]})` : 'no key yet — "How do I get a key?" below shows where to find one',
    );
    text.append(el('div', 'mm-set-label', 'Your key'), hint);

    const input = el('input', 'mm-btn mt-key-input');
    input.type = 'password';
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.placeholder = s.key_hint[p] ? `saved ${s.key_hint[p]} — paste to replace` : 'paste your key here';
    // Keys are typed into the game's menu, not the world: keep play keys out.
    input.addEventListener('keydown', (e) => e.stopPropagation());
    input.addEventListener('input', () => {
      this.typed[p] = input.value.trim();
      this.syncApply();
    });

    const check = btn('mm-btn mm-set-value', 'Check key');
    check.addEventListener('click', () => void this.checkKey(p, input, hint, check));
    const box = el('div', 'mt-key-box');
    box.append(input, check);
    row.append(text, box);
    return row;
  }

  private async checkKey(p: LlmCloudId, input: HTMLInputElement, hint: HTMLElement, b: HTMLButtonElement): Promise<void> {
    if (this.busy) return;
    const typed = input.value.trim();
    if (!typed && !this.state!.key_hint[p]) {
      hint.textContent = 'Paste a key first.';
      return;
    }
    b.disabled = true;
    hint.textContent = 'Asking…';
    try {
      // Check a pasted key BEFORE saving it: a rejected key must never replace
      // one that works. A passing-trouble answer (offline, busy) still saves it.
      // The chosen model's reasoning effort rides the check (a custom NanoGPT id is
      // saved only on Use, so the server cannot yet read it from the saved row).
      const row = [...(this.state?.models[p] ?? []), ...(p === 'nanogpt' && this.custom ? [this.custom] : [])]
        .find((r) => r.id === this.model[p]);
      const res: LlmCheck = await this.mm.ctx.api.checkLlmKey(p, this.model[p], typed || undefined, row?.reasoning);
      const transient = ['offline', 'overloaded', 'rate_limited'].includes(res.reason);
      if (typed && (res.ok || transient)) {
        const saved = await this.mm.ctx.api.setLlmKey(p, typed);
        this.state!.key_hint[p] = saved.key_hint;
        this.typed[p] = '';
        input.value = '';
        input.placeholder = `saved ${saved.key_hint} — paste to replace`;
      }
      hint.textContent = res.ok
        ? `✓ the key works (${this.state!.key_hint[p]})`
        : reasonWords(res.reason, p) +
          (typed && !transient ? ' The key was not saved.' : '') +
          (res.message && !res.reason ? ` (${res.message})` : '');
    } catch (e: unknown) {
      const detail = (e as { detail?: unknown } | null)?.detail;
      hint.textContent = typeof detail === 'string' ? detail : 'Could not check the key — is the game still starting?';
    } finally {
      b.disabled = false;
      this.syncApply();
    }
  }

  private customRow(): HTMLElement {
    const wrap = el('div', 'mt-adv');
    const toggle = btn('mm-btn mm-set-value mt-adv-toggle', this.custom ? 'Advanced ▾' : 'Advanced ▸');
    const panel = el('div', 'mt-adv-panel');
    panel.hidden = !this.custom;
    toggle.addEventListener('click', () => {
      panel.hidden = !panel.hidden;
      toggle.querySelector('.mm-btn-label')!.textContent = panel.hidden ? 'Advanced ▸' : 'Advanced ▾';
    });

    const hint = el(
      'div',
      'mm-btn-sub',
      'Any model NanoGPT lists, by its id (for example anthropic/claude-opus-5.5). Untested models may garble the game’s replies.',
    );
    const input = el('input', 'mm-btn mt-key-input');
    input.type = 'text';
    input.spellcheck = false;
    input.placeholder = 'provider/model-id';
    if (this.custom) input.value = this.custom.id;
    input.addEventListener('keydown', (e) => e.stopPropagation());
    const look = btn('mm-btn mm-set-value', 'Look up');
    look.addEventListener('click', async () => {
      const id = input.value.trim();
      if (!id) return;
      look.disabled = true;
      hint.textContent = 'Looking it up on NanoGPT…';
      try {
        const res = await this.mm.ctx.api.lookupNanoModel(id);
        if (res.ok && res.row) {
          this.custom = { ...res.row, custom: true };
          this.model.nanogpt = res.row.id;
          this.render();
          this.status.textContent = res.row.warn
            ? `Added ${res.row.label}. ${res.row.warn}`
            : `Added ${res.row.label} (${BAND_WORDS[res.row.band] ?? res.row.band}${res.row.subscription ? ', covered by the subscription' : ''}).`;
        } else {
          hint.textContent = res.message || 'NanoGPT does not list that id.';
        }
      } catch {
        hint.textContent = 'Could not reach NanoGPT to look it up.';
      } finally {
        look.disabled = false;
      }
    });
    const box = el('div', 'mt-key-box');
    box.append(input, look);
    panel.append(hint, box);
    wrap.append(toggle, panel);
    return wrap;
  }

  private subLine(): HTMLElement {
    const line = el('div', 'mm-btn-sub mt-cost', '');
    void this.mm.ctx.api
      .llmSubUsage()
      .then((u) => {
        if (!u.subscribed) {
          line.textContent =
            'No NanoGPT subscription on this key: no new portraits are painted unless you allow paying per portrait (about a cent each) under General › Painted portraits.';
        } else {
          const left = u.images_left != null ? `Subscription: ${u.images_left} portraits left today.` : 'Subscription active.';
          // The key's own billing setting can bypass the subscription (tutorial step 4).
          const mode =
            u.recommended_mode && u.recommended_mode !== 'subscription'
              ? ' This key is set to pay from your balance first — set its Billing to "subscription first" on the NanoGPT API page.'
              : '';
          line.textContent = left + mode;
        }
      })
      .catch(() => {});
    return line;
  }

  // ---- apply -------------------------------------------------------------

  private applyBtn: HTMLButtonElement | null = null;

  private applyBar(): HTMLElement {
    const bar = el('div', 'mt-apply');
    const b = btn('mm-btn mt-apply-btn', 'Use');
    this.applyBtn = b;
    b.addEventListener('click', () => void this.apply(b));
    bar.append(b, this.status);
    this.syncApply();
    return bar;
  }

  /** What Apply would change, or '' when nothing. */
  private pending(): '' | 'provider' | 'model' {
    const s = this.state;
    if (!s) return '';
    if (this.pick !== s.provider) return 'provider';
    if (this.pick !== 'local' && this.model[this.pick] !== s.chosen_model[this.pick]) return 'model';
    return '';
  }

  private syncApply(): void {
    const b = this.applyBtn;
    const s = this.state;
    if (!b || !s) return;
    const what = this.pending();
    const needKey = this.pick !== 'local' && !s.key_hint[this.pick] && !this.typed[this.pick];
    const needLocal = this.pick === 'local' && !s.local_available;
    b.hidden = what === '';
    b.disabled = this.busy || needKey || needLocal || (what === 'provider' && !!s.env_pinned);
    // Any change after the confirm was armed re-asks: a switch to Opus must show its price.
    delete b.dataset.armed;
    const label = b.querySelector('.mm-btn-label')!;
    label.textContent = what === 'provider' ? `Use ${CARD[this.pick].title}` : 'Use this model';
    if (needKey && what) this.status.textContent = 'Add and check a key first.';
    else if (needLocal && what && s.download?.state !== 'downloading') {
      this.status.textContent = 'Download a local model above (or set a custom .gguf) first.';
    }
  }

  private async apply(b: HTMLButtonElement): Promise<void> {
    const s = this.state;
    const what = this.pending();
    if (!s || !what || this.busy) return;
    const model = this.pick === 'local' ? this.pendingLocalModel : this.model[this.pick];
    const cur = this.pick !== 'local' ? [...s.models[this.pick], ...(this.custom ? [this.custom] : [])].find((r) => r.id === model) : null;

    if (what === 'provider' && b.dataset.armed !== '1') {
      // Ask first: a provider change restarts the realm.
      b.dataset.armed = '1';
      b.querySelector('.mm-btn-label')!.textContent = 'Restart and switch';
      this.status.textContent =
        `Switching to ${CARD[this.pick].title} restarts the realm (about ${this.pick === 'local' ? 'a minute' : 'ten seconds'}). ` +
        'Your game is saved; any open conversation will close.' +
        (cur?.warn ? ` ${cur.warn}` : '');
      return;
    }
    delete b.dataset.armed;
    this.stopPoll();
    this.busy = true;
    b.disabled = true;

    // A key pasted but never checked: save it first, or Use would launch the old one.
    if (this.pick !== 'local' && this.typed[this.pick]) {
      try {
        const saved = await this.mm.ctx.api.setLlmKey(this.pick, this.typed[this.pick]);
        s.key_hint[this.pick] = saved.key_hint;
        this.typed[this.pick] = '';
      } catch (e: unknown) {
        const detail = (e as { detail?: unknown } | null)?.detail;
        this.status.textContent = typeof detail === 'string' ? detail : 'Could not save the key.';
        this.busy = false;
        b.disabled = false;
        return;
      }
    }

    const bootBefore = await this.mm.ctx.worlds
      .active()
      .then((a) => a.boot_id ?? null)
      .catch(() => null);
    this.status.textContent = what === 'provider' ? 'Changing the voices…' : 'Changing the model…';
    this.status.classList.add('mm-status-live');
    let out: { restart: boolean };
    try {
      out = await this.mm.ctx.api.applyLlm(this.pick, model);
    } catch (e: unknown) {
      const detail = (e as { detail?: unknown } | null)?.detail;
      this.status.classList.remove('mm-status-live');
      this.status.textContent = typeof detail === 'string' ? detail : 'Could not change it — try again in a moment.';
      this.busy = false;
      b.disabled = false;
      return;
    }
    if (!out.restart) {
      this.status.classList.remove('mm-status-live');
      this.status.textContent = 'Done — the next words come from the new model.';
      this.busy = false;
      await this.load();
      return;
    }
    await this.waitForRestart(bootBefore);
  }

  /** The backend is restarting: wait for a NEW process, then reload into where we were. */
  private async waitForRestart(bootBefore: string | null): Promise<void> {
    const deadline = Date.now() + 180_000;
    const wasInGame = this.mm.inGame;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 1500));
      try {
        if (!(await this.mm.ctx.api.available())) continue;
        const active = await this.mm.ctx.worlds.active();
        // /api/health answers from the OLD process for a few seconds while it settles.
        if (bootBefore && active.boot_id === bootBefore) continue;
        reloadInto(wasInGame && active.world_id ? `world:${active.world_id}` : 'menu');
        return;
      } catch {
        /* keep polling */
      }
    }
    this.status.classList.remove('mm-status-live');
    this.status.textContent = 'The realm did not answer after the change — reload the page.';
    this.busy = false;
    if (this.applyBtn) this.applyBtn.disabled = false;
  }

  // ---- the guide pages -----------------------------------------------------

  private guide(p: LlmCloudId): HTMLElement {
    const page = el('div', 'mt-guide');
    const back = btn('mm-btn mm-set-value', '‹ Back');
    back.addEventListener('click', () => {
      this.view = 'cards';
      this.render();
    });
    page.append(back);

    const h = (t: string): HTMLElement => el('div', 'mt-guide-h', t);
    const para = (t: string): HTMLElement => el('p', 'mt-guide-p', t);
    const step = (n: number, t: string, link?: { label: string; url: string }): HTMLElement => {
      const li = el('div', 'mt-step');
      li.append(el('span', 'mt-step-n', String(n)));
      const body = el('div', 'mt-step-body');
      body.append(el('div', 'mt-guide-p', t));
      if (link) body.append(this.linkRow(link.label, link.url));
      li.append(body);
      return li;
    };

    if (p === 'claude') {
      page.append(
        h('Getting a Claude key'),
        para("Claude's voices are paid by the word, from credit you buy in advance. Nothing is charged beyond what you put in."),
        step(1, 'Make an account on the Claude developer console — this is separate from a Claude chat account.', {
          label: 'platform.claude.com',
          url: 'https://platform.claude.com/',
        }),
        step(
          2,
          'Buy some credit: Settings › Billing › Buy credits. A Claude Pro chat subscription does not pay for this, and there is no free trial credit. Credit lasts a year.',
          { label: 'Billing page', url: 'https://platform.claude.com/settings/billing' },
        ),
        step(3, 'Make a key: Settings › API keys › Create key. Copy it — it starts with sk-ant- — and paste it into the key box here, then press Check key.', {
          label: 'API keys page',
          url: 'https://platform.claude.com/settings/keys',
        }),
        para(
          'What it costs: Haiku is a few cents to some tens of cents for an hour of play; Sonnet several times that. The key box shows what this session has cost so far.',
        ),
        para('Portraits: Claude does not paint. On a full install with a strong graphics card, the game still paints them on your computer.'),
      );
    } else {
      page.append(
        h('Getting a NanoGPT key'),
        para('NanoGPT gives one key for many models, and paints portraits too.'),
        step(1, 'Make an account.', { label: 'nano-gpt.com', url: 'https://nano-gpt.com/' }),
        step(
          2,
          'Choose how to pay. The subscription covers the open models (Gemma 4 31B, DeepSeek) and includes about a hundred portraits a day — the page shows the current price. Or top up a balance and pay as you go; that is needed for Gemini Hydrogen, and for any dearer model you name under Advanced.',
          { label: 'Subscription', url: 'https://nano-gpt.com/subscription' },
        ),
        this.linkRow('Top up a balance', 'https://nano-gpt.com/balance'),
        step(3, 'Make a key: on the API page, press Create API key, copy it, paste it into the key box here and press Check key.', {
          label: 'API page',
          url: 'https://nano-gpt.com/api',
        }),
        step(
          4,
          'If you subscribe: open the key’s settings › Billing and leave it on "subscription first", so the covered models use the subscription before your balance.',
        ),
      );
    }
    return page;
  }

  private linkRow(label: string, url: string): HTMLElement {
    const row = el('div', 'mt-link');
    const open = btn('mm-btn mm-set-value', `Open ${label}`);
    const copy = btn('mm-btn mm-set-value', 'Copy link');
    const said = el('span', 'mm-btn-sub mt-link-url', url);
    open.addEventListener('click', () => {
      void this.mm.ctx.api
        .openGuideUrl(url)
        .then(() => {
          said.textContent = `${url} — opened in your browser`;
        })
        .catch(() => {
          said.textContent = `${url} — could not open it; copy the link instead`;
        });
    });
    copy.addEventListener('click', () => {
      void navigator.clipboard
        ?.writeText(url)
        .then(() => {
          said.textContent = `${url} — copied`;
        })
        .catch(() => {
          said.textContent = url;
        });
    });
    row.append(open, copy, said);
    return row;
  }
}
