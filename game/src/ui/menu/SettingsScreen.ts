/**
 * SettingsScreen — shared by the start screen and the pause menu (the
 * `back` opt says where Return goes). Rows are descriptor-driven; values
 * persist through core/settings (localStorage) and apply immediately.
 */
import { el, btn } from './dom';
import { settings, saveSettings, effectiveUiScale } from '../../core/settings';
import type { DialogueModelId } from '../../core/settings';
import { SOVEREIGN_DIST } from '../../net/BackendAPI';
import type { MenuManager } from './MenuManager';
import { renderControls } from '../ControlsSheet';
import { ModelTab } from './ModelTab';

export interface SettingsOpts {
  back?: 'start' | 'pause';
  /** Open on this tab (the start screen sends a new API-only player to Model). */
  tab?: 'model';
}

const TABS = ['General', 'Model', 'Graphics', 'Controls'] as const;
const MODEL_TAB = 1;

/**
 * Which tab was open last.
 *
 * MODULE level, not instance: MenuManager.mount() constructs a FRESH
 * SettingsScreen on every show(), so an instance field would forget the tab
 * every time you closed the menu — and someone tuning brightness against a
 * dark hall is going to open this screen a dozen times in a row.
 */
let lastTab = 0;

export class SettingsScreen {
  constructor(private readonly mm: MenuManager) {}

  // The tier row and the model row both relaunch the ONE llama-server, so they
  // share a busy flag (two reloads at once fight over the card), and the tier
  // row tells the model row when Ultra is picked: Ultra always runs the 31B,
  // so the model choice is locked rather than left showing a model that is
  // not the one running.
  private llmBusy = false;
  private syncModelRowToTier: (tier: string) => void = () => {};
  /** The Graphics card row tells the perf and portraits rows the backend changed. */
  private syncPerfToGpu: (gpu: string) => void = () => {};
  private syncPortraits: () => void = () => {};

  mount(host: HTMLElement, opts?: unknown): void {
    const back = (opts as SettingsOpts | undefined)?.back ?? (this.mm.inGame ? 'pause' : 'start');
    if ((opts as SettingsOpts | undefined)?.tab === 'model') lastTab = MODEL_TAB;

    const wrap = el('div', 'mm-home');
    wrap.append(el('div', 'mm-title mm-title-small', 'Settings'), el('div', 'mm-rule'));

    const strip = el('div', 'mm-set-tabs');
    const body = el('div');
    const chips: HTMLButtonElement[] = [];
    const goTo = (i: number): void => {
      lastTab = i;
      chips.forEach((c, n) => c.classList.toggle('wz-active', n === i));
      body.textContent = '';
      body.append(
        i === 3 ? this.controlsTab() : i === 2 ? this.graphicsTab() : i === MODEL_TAB ? this.modelTab() : this.generalTab(),
      );
    };
    TABS.forEach((t, i) => {
      const chip = btn('wz-step', t);
      chip.addEventListener('click', () => goTo(i));
      chips.push(chip);
      strip.append(chip);
    });
    wrap.append(strip, body);
    goTo(lastTab);

    const nav = el('div', 'mm-nav');
    const ret = btn('mm-btn', 'Return');
    ret.addEventListener('click', () => this.mm.show(back));
    nav.append(ret);
    wrap.append(nav);
    host.append(wrap);
  }

  /**
   * Where the voices come from: the local model (its three rows, unchanged),
   * Claude or NanoGPT (ModelTab.ts). The local rows are built here so they keep
   * their shared busy flag and their tier/model coupling.
   */
  private modelTab(): HTMLElement {
    return new ModelTab(this.mm, () => [this.gpuBackendRow(), this.perfModeRow(), this.dialogueModelRow()]).build();
  }

  /** Every key the game answers to — the same leaf F1 opens in play. */
  private controlsTab(): HTMLElement {
    const box = el('div', 'mm-controls');
    box.append(renderControls());
    return box;
  }

  private generalTab(): HTMLElement {
    const list = el('div', 'mm-nav mm-settings-list');

    // --- edge pan (wired to CameraRig's fallback) ----------------------
    list.append(
      this.toggleRow(
        'Edge panning',
        'pan the camera at the screen edge — applies when the view changes',
        () => settings.current.edgePan,
        (v) => saveSettings({ edgePan: v }),
      ),
    );

    // --- show dice rolls (challenge system) -----------------------------
    list.append(
      this.toggleRow(
        'Show dice rolls',
        'reveal the hidden d100 checks behind persuasion, threats, deceit and the like',
        () => settings.current.showRolls,
        (v) => saveSettings({ showRolls: v }),
      ),
    );

    // --- the editor (the lord's body speaks before he does) --------------
    list.append(
      this.toggleRow(
        'The body speaks',
        'drunk, sleepless, starving or frayed, your typed words are rewritten before anyone hears them — off spares the words only; the bars, the dice and the cards still run',
        () => settings.current.editorEnabled,
        (v) => {
          saveSettings({ editorEnabled: v });
          void this.mm.ctx.api.setEditorEnabled(v).catch(() => {});
        },
      ),
    );

    // --- auto winter coat (automatic outdoor coat in cold weather) -------
    list.append(
      this.toggleRow(
        'Auto winter coat',
        'put on your winter coat automatically when stepping outside into cold weather, and slip it off indoors — off leaves dressing wholly to you',
        () => settings.current.autoWinterCoat,
        (v) => {
          saveSettings({ autoWinterCoat: v });
          void this.mm.ctx.api.setAutoWinterCoat(v).catch(() => {});
        },
      ),
    );

    // --- tutorial tips & reset ------------------------------------------
    list.append(
      this.toggleRow(
        'First-time tutorial tips',
        'show a brief guide card the first time you open a deeper panel or system',
        () => settings.current.tutorialTips,
        (v) => this.mm.ctx.ui.tutorial.controller.setTipsEnabled(v),
      ),
    );
    {
      const row = el('div', 'mm-row mm-set-row');
      const text = el('div', 'mm-set-text');
      const hint = el('div', 'mm-btn-sub', 'clear remembered tips so every first-time guide card can appear again');
      text.append(el('div', 'mm-set-label', 'Reset tutorial tips'), hint);
      const resetBtn = btn('mm-btn mm-set-value', 'Reset');
      resetBtn.addEventListener('click', () => {
        this.mm.ctx.ui.tutorial.controller.resetAllTips();
        resetBtn.querySelector('.mm-btn-label')!.textContent = 'Reset ✓';
        hint.textContent = 'all first-time tips have been cleared — they will show again on your next visit';
      });
      row.append(text, resetBtn);
      list.append(row);
    }

    // --- debug mode (developer x-ray: dossier + dice + idle monitor) -----
    list.append(
      this.toggleRow(
        'Debug mode',
        'the developer x-ray: clicking a character reveals EVERYTHING the world stores (secrets, hidden traits, raw feeling scores, memories, every relationship), the hidden dice rolls are shown, and an idle-engine monitor opens so you can watch — and pause — what the background souls decide',
        () => settings.current.debugDossier,
        (v) => saveSettings({ debugDossier: v }),
      ),
    );

    // The graphics card, performance mode and dialogue model rows moved to the
    // Model tab (Settings > Model: local, Claude or NanoGPT — user 2026-11-21).

    // --- painted portraits (the OTHER model that wants the GPU) ----------
    list.append(this.portraitsRow());

    // --- intimate scenes: fade to black (default) or play it out ----------
    if (!SOVEREIGN_DIST) {
      list.append(this.intimacyRow());
    }

    // --- UI scale -------------------------------------------------------
    list.append(
      this.stepperRow(
        'Interface scale',
        0.8,
        // 2.0. NOT finer than 0.1 a press: nudge() rounds to one decimal, so a
        // smaller step is a button that silently does nothing.
        2.0,
        0.1,
        () => settings.current.uiScale,
        (v) => saveSettings({ uiScale: v }),
        // Say so when the screen cannot show what was asked for. Otherwise the
        // + button reads as broken: the number climbs and nothing moves.
        (v) => {
          const eff = effectiveUiScale(v);
          return Math.abs(eff - v) < 0.005
            ? `${Math.round(v * 100)}%`
            : `${Math.round(v * 100)}% — this screen fits ${Math.round(eff * 100)}%`;
        },
      ),
    );

    // --- volume (placeholder until the minstrels arrive) ----------------
    list.append(
      this.stepperRow(
        'Volume',
        0,
        1,
        0.1,
        () => settings.current.volume,
        (v) => saveSettings({ volume: v }),
        (v) => `${Math.round(v * 100)}% — for the minstrels to come`,
      ),
    );

    return list;
  }

  /**
   * The renderer's own tab.
   *
   * Deliberately NOT folded into perfMode, which lives one tab over: that one
   * relaunches llama-server and costs 30-90 seconds of no dialogue. This one
   * touches nothing but the scene. Overloading the two would mean a player
   * turning off rain silently killed the conversation model for a minute.
   */
  private graphicsTab(): HTMLElement {
    const list = el('div', 'mm-nav mm-settings-list');

    list.append(this.graphicsPresetRow());

    // The escape hatch for a night that is too dark to play. Its default sits
    // at the tuned value, so a player who disagrees raises it rather than us
    // guessing on their monitor's behalf.
    list.append(
      this.sliderRow(
        'Brightness',
        0.6,
        1.6,
        () => settings.current.brightness,
        (v) => saveSettings({ brightness: v }),
        (v) => `${Math.round(v * 100)}% — raise it if the nights are too dark to walk`,
      ),
    );

    list.append(
      this.toggleRow(
        'Day and night',
        'let the world clock drive the sun, the sky and how dark it gets — off holds the world at noon',
        () => settings.current.dayNight,
        (v) => saveSettings({ dayNight: v }),
      ),
      this.toggleRow(
        '3D people',
        'the people you have met are carved wooden figures as their bodies are made; off shows everyone as a ghost',
        () => settings.current.people3d,
        (v) => saveSettings({ people3d: v }),
      ),
      this.toggleRow(
        'Shadows',
        'cast shadows outdoors — the most expensive single thing here; applies when the view changes',
        () => settings.current.shadows,
        (v) => saveSettings({ shadows: v }),
      ),
      this.toggleRow(
        'Weather',
        'rain, snow and overcast skies; applies when the view changes',
        () => settings.current.weather,
        (v) => saveSettings({ weather: v }),
      ),
      this.toggleRow(
        'Ambient effects',
        'chimney smoke, embers over a hearth, dust turning in a shaft of window light; applies when the view changes',
        () => settings.current.ambientEffects,
        (v) => saveSettings({ ambientEffects: v }),
      ),
      this.toggleRow(
        'Cinematic conversation camera',
        'drop to eye level when a conversation begins — this is only the DEFAULT; C toggles it in play',
        () => settings.current.cinematicCamera,
        (v) => saveSettings({ cinematicCamera: v }),
      ),
      this.toggleRow(
        'Click to continue',
        'speech bubbles wait for a click instead of advancing on a read timer',
        () => settings.current.clickToContinue,
        (v) => saveSettings({ clickToContinue: v }),
      ),
      this.toggleRow(
        'Performance readout',
        'engine, frame rate, draw calls, triangles and card memory in the top-right corner (F3 also toggles it)',
        () => settings.current.perfHud,
        (v) => saveSettings({ perfHud: v }),
      ),
    );

    return list;
  }

  /** perfModeRow's presentation, without its backend calls or its lockout. */
  private graphicsPresetRow(): HTMLElement {
    const OPTIONS = [
      { id: 'auto', label: 'Auto', hint: 'pick by the free memory on your card (recommended)' },
      { id: 'low', label: 'Low', hint: 'no shadows, no weather, no ambient effects — the tone curve and the sun stay' },
      { id: 'medium', label: 'Medium', hint: 'everything on at a modest shadow resolution' },
      { id: 'high', label: 'High', hint: 'sharper shadows across four cascades — costs about 100MB of card memory' },
    ] as const;

    const row = el('div', 'mm-row mm-set-row');
    const text = el('div', 'mm-set-text');
    const hint = el('div', 'mm-btn-sub', '');
    text.append(el('div', 'mm-set-label', 'Quality'), hint);
    const select = el('select', 'mm-btn mm-set-value mm-set-select');
    for (const o of OPTIONS) {
      const opt = el('option', undefined, o.label);
      opt.value = o.id;
      select.append(opt);
    }
    row.append(text, select);

    const render = (): void => {
      const i = Math.max(0, OPTIONS.findIndex((o) => o.id === settings.current.graphics));
      select.value = OPTIONS[i].id;
      hint.textContent = OPTIONS[i].hint;
    };
    render();
    select.addEventListener('change', () => {
      saveSettings({ graphics: select.value as (typeof OPTIONS)[number]['id'] });
      render();
    });
    return row;
  }

  /**
   * A continuous slider — the first `type="range"` in the codebase.
   *
   * The two listeners are not belt-and-braces. `saveSettings` has no diffing
   * and writes localStorage plus dispatches `sovereign:settings` on every
   * call, so binding the save to `input` would fire a few hundred writes and
   * a few hundred re-dresses in one drag. The label follows the thumb live;
   * the save lands when the thumb is let go.
   */
  private sliderRow(
    label: string,
    min: number,
    max: number,
    get: () => number,
    set: (v: number) => void,
    fmt: (v: number) => string,
  ): HTMLElement {
    const row = el('div', 'mm-row mm-set-row');
    const text = el('div', 'mm-set-text');
    const value = el('div', 'mm-btn-sub', fmt(get()));
    text.append(el('div', 'mm-set-label', label), value);
    const range = el('input', 'mm-set-slider');
    range.type = 'range';
    range.min = String(min);
    range.max = String(max);
    range.step = '0.01';
    range.value = String(get());
    range.addEventListener('input', () => {
      value.textContent = fmt(Number(range.value));
    });
    range.addEventListener('change', () => {
      set(Number(range.value));
      value.textContent = fmt(get());
    });
    row.append(text, range);
    return row;
  }

  private toggleRow(
    label: string,
    hint: string,
    get: () => boolean,
    set: (v: boolean) => void,
  ): HTMLElement {
    const row = el('div', 'mm-row mm-set-row');
    const text = el('div', 'mm-set-text');
    text.append(el('div', 'mm-set-label', label), el('div', 'mm-btn-sub', hint));
    const toggle = btn('mm-btn mm-set-value', get() ? 'On' : 'Off');
    toggle.addEventListener('click', () => {
      set(!get());
      toggle.querySelector('.mm-btn-label')!.textContent = get() ? 'On' : 'Off';
    });
    row.append(text, toggle);
    return row;
  }

  private stepperRow(
    label: string,
    min: number,
    max: number,
    step: number,
    get: () => number,
    set: (v: number) => void,
    fmt: (v: number) => string,
  ): HTMLElement {
    const row = el('div', 'mm-row mm-set-row');
    const text = el('div', 'mm-set-text');
    const value = el('div', 'mm-btn-sub', fmt(get()));
    text.append(el('div', 'mm-set-label', label), value);
    const actions = el('div', 'mm-row-actions');
    const minus = btn('mm-btn mm-set-step', '−');
    const plus = btn('mm-btn mm-set-step', '+');
    const nudge = (dir: number): void => {
      const v = Math.min(max, Math.max(min, Math.round((get() + dir * step) * 10) / 10));
      set(v);
      value.textContent = fmt(get());
    };
    minus.addEventListener('click', () => nudge(-1));
    plus.addEventListener('click', () => nudge(1));
    actions.append(minus, plus);
    row.append(text, actions);
    return row;
  }

  /**
   * Painted faces — on/off for this machine, plus a "paint them now" for anyone
   * who will not wait for bedtime.
   *
   * Portraits cost the GPU: the image model and the dialogue model cannot share
   * a card, so painting takes the dialogue model down for a minute. That is why
   * it normally happens while the lord SLEEPS, and why it is worth being able to
   * switch off entirely.
   */
  private portraitsRow(): HTMLElement {
    const row = el('div', 'mm-row mm-set-row');
    const text = el('div', 'mm-set-text');
    const hint = el('div', 'mm-btn-sub', '');
    text.append(el('div', 'mm-set-label', 'Painted portraits'), hint);
    const value = btn('mm-btn mm-set-value', '...');
    const paint = btn('mm-btn mm-set-value', 'Paint now');
    paint.style.display = 'none';
    // NanoGPT without a subscription, or past today's portraits: painting would
    // spend the player's balance, so it waits for this explicit yes.
    const paid = btn('mm-btn mm-set-value', 'Pay per portrait: off');
    paid.style.display = 'none';
    row.append(text, paid, paint, value);

    let on = true;
    let queued = 0;
    let lowVram = false;
    let gpuBlocked = false;
    let blockedBy: string | null = null;
    let painter: string = 'comfy';
    let quota: { subscribed: boolean; images_left: number | null; paid_ok: boolean } | null = null;
    paid.addEventListener('click', () => {
      const next = !(quota?.paid_ok ?? false);
      paid.disabled = true;
      void this.mm.ctx.api
        .setPaidPortraits(next)
        .then(() => {
          if (quota) quota.paid_ok = next;
          render();
        })
        .catch(() => {})
        .finally(() => {
          paid.disabled = false;
        });
    });
    const nanoHint = (): string => {
      const q = quota;
      const pay = q?.paid_ok ? ' Paying per portrait from your balance (about a cent each).' : '';
      if (!q) return 'NanoGPT paints the faces over the internet; the world never pauses for them.';
      if (q.subscribed && (q.images_left ?? 0) > 0)
        return `NanoGPT paints the faces — ${q.images_left} left today on your subscription; the world never pauses for them.`;
      if (q.subscribed)
        return q.paid_ok
          ? `Today's subscription portraits are used up.${pay}`
          : "Today's subscription portraits are used up — they resume tomorrow, or allow paying per portrait.";
      return q.paid_ok
        ? `No NanoGPT subscription on this key.${pay}`
        : 'No NanoGPT subscription on this key: no new faces are painted unless you allow paying per portrait (about a cent each).';
    };
    const setLabel = (t: string): void => {
      value.querySelector('.mm-btn-label')!.textContent = t;
    };
    const render = (): void => {
      const needPay = painter === 'nanogpt' && !!quota && (!quota.subscribed || (quota.images_left ?? 0) <= 0);
      paid.style.display = on && needPay ? '' : 'none';
      paid.querySelector('.mm-btn-label')!.textContent = quota?.paid_ok ? 'Pay per portrait: on' : 'Pay per portrait: off';
      if (painter === 'nanogpt' && !gpuBlocked) {
        setLabel(on ? 'On' : 'Off');
        hint.textContent = on
          ? (queued > 0 ? `${queued} soul${queued === 1 ? '' : 's'} await the painter. ` : '') + nanoHint()
          : 'no new faces are painted; those already painted are still shown';
        // Nothing can be painted until the player allows paying (or the quota returns).
        paint.style.display = on && queued > 0 && !(needPay && !quota?.paid_ok) ? '' : 'none';
        return;
      }
      if (gpuBlocked) {
        // The painter is a CUDA program: on the Vulkan build no new face is
        // painted, but the faces a world already has can still be shown.
        setLabel(on ? 'On' : 'Off');
        hint.textContent =
          blockedBy === 'api'
            ? on
              ? 'faces already painted are shown; no new ones are painted — NanoGPT paints them (Settings › Model), or a full install with an NVIDIA card'
              : 'faces already painted are still shown; no new ones are painted on this machine with this model'
            : on
              ? 'faces already painted are shown; new ones need an NVIDIA card — this machine runs on Vulkan (Settings › Model)'
              : 'faces already painted are still shown; new ones need an NVIDIA card — this machine runs on Vulkan';
        paint.style.display = 'none';
        return;
      }
      setLabel(on ? 'On' : 'Off');
      if (on) {
        const base =
          queued > 0
            ? `${queued} soul${queued === 1 ? '' : 's'} await the painters — they work while you sleep`
            : 'faces are painted while you sleep; strangers keep their initials';
        // On a low-VRAM machine the GPU has to stop the dialogue model to paint,
        // so be honest that turning them on has a cost.
        hint.textContent = lowVram
          ? `${base}. On this machine the world pauses a moment each night to paint.`
          : base;
      } else {
        // Off stops the PAINTER only: faces already painted still show (user 11-23).
        hint.textContent = lowVram
          ? 'off by default — this machine is low on VRAM. Faces already painted still show; turn this on to paint new ones, but the world will pause to paint each night.'
          : 'no new faces are painted; those already painted are still shown';
      }
      paint.style.display = on && queued > 0 ? '' : 'none';
    };

    const sync = (): void => {
      void this.mm.ctx.api
        .getPortraitsSetting()
        .then((s) => {
          on = s.machine;
          queued = s.queued;
          lowVram = !!s.low_vram;
          gpuBlocked = !!s.gpu_blocked;
          blockedBy = s.blocked_by ?? null;
          painter = s.painter ?? 'comfy';
          quota = s.nanogpt_quota ?? null;
          render();
          if (!s.world) hint.textContent = 'this world was forged without portraits';
        })
        .catch(() => {
          /* backend not up yet */
        });
    };
    sync();
    this.syncPortraits = sync;

    value.addEventListener('click', () => {
      on = !on;
      render();
      void this.mm.ctx.api.setPortraitsSetting(on).then((s) => {
        on = s.machine;
        queued = s.queued;
        lowVram = !!s.low_vram;
        gpuBlocked = !!s.gpu_blocked;
          blockedBy = s.blocked_by ?? null;
        render();
      });
    });

    paint.addEventListener('click', () => {
      paint.style.display = 'none';
      hint.textContent =
        painter === 'nanogpt'
          ? 'NanoGPT is painting them now…'
          : 'The painters begin... the world will be quiet a moment.';
      void this.mm.ctx.api.paintPortraitsNow().catch((e: unknown) => {
        const detail = (e as { detail?: unknown } | null)?.detail;
        hint.textContent = typeof detail === 'string' && detail ? detail : 'The painters could not begin.';
      });
    });

    return row;
  }

  /**
   * Intimate scenes — a machine-level choice the backend keeps
   * (machine_settings.json, /api/intimacy-mode). "Fade to black" (the
   * default): an accepted intimacy offer passes as one closed-door passage
   * while an hour goes by. "Play it out": the scene goes on turn by turn.
   */
  private intimacyRow(): HTMLElement {
    const row = el('div', 'mm-row mm-set-row');
    const text = el('div', 'mm-set-text');
    const hint = el('div', 'mm-btn-sub', '');
    text.append(el('div', 'mm-set-label', 'Intimate scenes'), hint);
    const value = btn('mm-btn mm-set-value', '...');
    row.append(text, value);

    let mode: 'fade' | 'play' = 'fade';
    const render = (): void => {
      value.querySelector('.mm-btn-label')!.textContent = mode === 'fade' ? 'Fade to black' : 'Play it out';
      hint.textContent = mode === 'fade'
        ? 'the door closes: an hour passes, told in a short passage'
        : 'the scene goes on turn by turn, in your own words';
    };
    render();
    void this.mm.ctx.api
      .getIntimacyMode()
      .then((s) => {
        mode = s.saved === 'play' ? 'play' : 'fade';
        render();
      })
      .catch(() => {
        /* backend not up yet: the default stands */
      });
    value.addEventListener('click', () => {
      mode = mode === 'fade' ? 'play' : 'fade';
      render();
      void this.mm.ctx.api.setIntimacyMode(mode).then((s) => {
        mode = s.saved === 'play' ? 'play' : 'fade';
        render();
      }).catch(() => {
        hint.textContent = 'the choice could not be saved just now';
      });
    });
    return row;
  }

  /**
   * LLM quality/speed tier — a cycling selector (there is no dropdown here).
   * Each click steps Auto -> Low -> Mid -> 16 GB -> High -> Ultra and POSTs to the
   * backend, which relaunches llama-server with different MoE-offload flags
   * (~30-60s). On mount it syncs to the backend's saved/running mode + shows
   * VRAM. The internal mode ids (low/balanced/mid16/performance/ultra) are the
   * API contract and stay put; only the player-facing names are the friendly
   * Low/Mid/16 GB/High/Ultra tiers. AUTO detects the hardware and picks the best of
   * Low/Mid/16 GB/High — it never lands on Ultra, which is a deliberate hand-pick for
   * quality over speed (the 31B dense model).
   */
  private perfModeRow(): HTMLElement {
    const OPTIONS = [
      { id: 'auto', label: 'Auto', hint: 'detect your graphics card and pick the best fit (recommended)' },
      { id: 'low', label: 'Low · 8 GB', hint: 'for an 8 GB card: the model is split between the card and system RAM (16 GB+ RAM). New worlds are built with the Fast model, then play uses your choice below' },
      { id: 'balanced', label: 'Mid · 12 GB', hint: 'for a 12 GB card such as the RTX 3060. New worlds are built with the Fast model, then play uses your choice below' },
      { id: 'mid16', label: '16 GB', hint: 'for a 16 GB card: more of the model on the card, longer memory of the conversation. New worlds are built with the Fast model, then play uses your choice below' },
      { id: 'performance', label: 'High · 24 GB', hint: 'the whole model on a 24 GB+ card — fastest replies' },
      { id: 'ultra', label: 'Ultra · 32 GB', hint: 'the larger 31B DENSE model for everything — richer but ~2x slower turns; needs a 32 GB card' },
    ] as const;

    const row = el('div', 'mm-row mm-set-row');
    const text = el('div', 'mm-set-text');
    const hint = el('div', 'mm-btn-sub', '');
    text.append(el('div', 'mm-set-label', 'Performance mode'), hint);

    // A real dropdown (native <select>): the whole ladder is visible at a
    // glance and one pick applies it — no more click-cycling blind through
    // five tiers to reach the one you want.
    const select = el('select', 'mm-btn mm-set-value mm-set-select');
    for (const o of OPTIONS) {
      const opt = el('option', undefined, o.label);
      opt.value = o.id;
      select.append(opt);
    }
    row.append(text, select);

    const idx = (): number => {
      const i = OPTIONS.findIndex((o) => o.id === settings.current.perfMode);
      return i < 0 ? 0 : i;
    };
    // Auto reads the card through nvidia-smi, so on the Vulkan build it is
    // greyed and the player picks the tier for their card's memory (user,
    // 2026-10-30: no auto-detection on that path).
    let vulkan = false;
    const autoOpt = select.options[0];
    const render = (): void => {
      autoOpt.disabled = vulkan;
      autoOpt.textContent = vulkan ? 'Auto (NVIDIA only)' : OPTIONS[0].label;
      select.value = OPTIONS[idx()].id;
      hint.textContent =
        vulkan && OPTIONS[idx()].id === 'auto'
          ? "pick the tier that matches your graphics card's memory — running Low until you do"
          : OPTIONS[idx()].hint;
      this.syncModelRowToTier(OPTIONS[idx()].id);
    };
    render();
    this.syncPerfToGpu = (gpu: string): void => {
      vulkan = gpu === 'vulkan';
      render();
    };

    // Sync the display to the backend's saved/running mode (localStorage may
    // differ from this machine's saved mode) and show detected VRAM once known.
    void this.mm.ctx.api
      .getPerfMode()
      .then((info) => {
        if (info.llm && info.llm !== 'local') {
          row.style.display = 'none';
          return;
        }
        vulkan = info.gpu_backend === 'vulkan';
        const found = OPTIONS.find((o) => o.id === info.saved);
        if (found) saveSettings({ perfMode: found.id });
        render();
        const vram = info.vram ? ` - ${info.vram.free_gb}GB free / ${info.vram.total_gb}GB` : '';
        const running =
          info.active && info.active !== settings.current.perfMode ? ` (running: ${info.active})` : '';
        hint.textContent += vram + running;
      })
      .catch(() => {
        /* backend not up yet — the static hints stand */
      });

    select.addEventListener('change', () => {
      if (this.llmBusy) {
        select.value = OPTIONS[idx()].id; // ignore mid-reload changes; snap back
        return;
      }
      const pick = OPTIONS.find((o) => o.id === select.value) ?? OPTIONS[0];
      this.llmBusy = true;
      select.disabled = true;
      saveSettings({ perfMode: pick.id });
      this.syncModelRowToTier(pick.id);
      hint.textContent = 'Reloading the model... this takes ~30-60s.';
      void this.mm.ctx.api
        .setPerfMode(pick.id)
        .then((res) => {
          const applied = OPTIONS.find((o) => o.id === res.saved);
          if (applied) saveSettings({ perfMode: applied.id });
          render();
          if (res.requested !== res.active) {
            hint.textContent = `${OPTIONS[idx()].hint} - ${pick.label} did not fit, running ${res.active}`;
          } else {
            hint.textContent = `${OPTIONS[idx()].hint} - applied`;
          }
        })
        .catch((e: unknown) => {
          const detail = (e as { detail?: unknown } | null)?.detail;
          hint.textContent = `Could not apply - ${typeof detail === 'string' ? detail : 'the model failed to reload'}`;
        })
        .finally(() => {
          this.llmBusy = false;
          select.disabled = false;
          this.syncModelRowToTier(OPTIONS[idx()].id);
        });
    });
    return row;
  }

  /**
   * Graphics card — which llama.cpp build runs the dialogue model: CUDA for
   * NVIDIA, Vulkan for AMD (and anything else). Always the player's pick; the
   * game never switches it for them (user, 2026-10-30). Vulkan also turns the
   * painter off, since ComfyUI's torch is CUDA-only.
   */
  private gpuBackendRow(): HTMLElement {
    const OPTIONS = [
      {
        id: 'cuda',
        label: 'NVIDIA (CUDA)',
        hint: 'the dialogue model runs on CUDA — the fastest choice for an NVIDIA card. Painted portraits are available.',
      },
      {
        id: 'vulkan',
        label: 'AMD or other (Vulkan)',
        hint: "the dialogue model runs on Vulkan, for AMD (and other) cards. Pick your Performance mode by your card's memory below; painted portraits are unavailable.",
      },
    ] as const;
    let current = 'cuda';

    const row = el('div', 'mm-row mm-set-row');
    const text = el('div', 'mm-set-text');
    const hint = el('div', 'mm-btn-sub', OPTIONS[0].hint);
    text.append(el('div', 'mm-set-label', 'Graphics card'), hint);
    const select = el('select', 'mm-btn mm-set-value mm-set-select');
    for (const o of OPTIONS) {
      const opt = el('option', undefined, o.label);
      opt.value = o.id;
      select.append(opt);
    }
    row.append(text, select);

    const render = (): void => {
      const o = OPTIONS.find((x) => x.id === current) ?? OPTIONS[0];
      select.value = o.id;
      select.disabled = this.llmBusy;
      hint.textContent = o.hint;
    };
    render();

    void this.mm.ctx.api
      .getPerfMode()
      .then((info) => {
        if (info.llm && info.llm !== 'local') {
          // A cloud provider answers: no card runs the model (the Model tab says which).
          row.style.display = 'none';
          return;
        }
        current = info.gpu_backend ?? 'cuda';
        for (const g of info.gpu_backends ?? []) {
          const opt = [...select.options].find((x) => x.value === g.id);
          if (opt && !g.available) {
            opt.disabled = true;
            opt.textContent += ' (not installed)';
          }
        }
        render();
      })
      .catch(() => {
        /* backend not up yet — the static hint stands */
      });

    select.addEventListener('change', () => {
      if (this.llmBusy) {
        render(); // ignore mid-reload changes; snap back
        return;
      }
      const pick = select.value;
      this.llmBusy = true;
      select.disabled = true;
      hint.textContent = 'Restarting the model on the other graphics driver... this takes ~30-90s (longer if the model is still starting).';
      this.syncPerfToGpu(pick);
      void this.mm.ctx.api
        .setGpuBackend(pick)
        .then((info) => {
          current = info.gpu_backend ?? pick;
          render();
          hint.textContent += ' - applied';
        })
        .catch((e: unknown) => {
          const detail = (e as { detail?: unknown } | null)?.detail;
          render();
          hint.textContent = `Could not switch - ${typeof detail === 'string' ? detail : 'the model would not start'}`;
        })
        .finally(() => {
          this.llmBusy = false;
          select.disabled = false;
          this.syncPerfToGpu(current);
          this.syncPortraits();
        });
    });
    return row;
  }

  private dialogueModelRow(): HTMLElement {
    const HINT =
      'Full: the 26B model, best writing; recommended for 12 GB cards and up (the default there). Fast: the small E4B model — it fits an 8 GB card whole, so replies are about 3x quicker there (the default on Low), but the people make more small mistakes.';
    const STATIC_MODELS: { id: string; label: string; available?: boolean }[] = [
      { id: '26b', label: 'Full (26B)' },
      { id: 'e4b', label: 'Fast (E4B)' },
    ];
    let modelsList = STATIC_MODELS;

    const row = el('div', 'mm-row mm-set-row');
    const text = el('div', 'mm-set-text');
    const hint = el('div', 'mm-btn-sub', HINT);
    text.append(el('div', 'mm-set-label', 'Dialogue model'), hint);

    const select = el('select', 'mm-btn mm-set-value mm-set-select');
    const populateOptions = (models: { id: string; label: string; available?: boolean }[]): void => {
      modelsList = models;
      select.textContent = '';
      for (const m of models) {
        const isUnavailable = m.available === false;
        const textLabel = isUnavailable ? `${m.label} (not installed)` : m.label;
        const opt = el('option', undefined, textLabel);
        opt.value = m.id;
        if (isUnavailable) {
          opt.disabled = true;
        }
        select.append(opt);
      }
    };
    populateOptions(STATIC_MODELS);
    row.append(text, select);

    const hintFor = (id: string): string =>
      id === 'custom'
        ? 'Custom local GGUF model (experimental) — runs with automatic VRAM fitting and no Gemma drafter.'
        : HINT;
    const idx = (): number => {
      const i = modelsList.findIndex((m) => m.id === settings.current.dialogueModel);
      if (i >= 0 && modelsList[i].available !== false) return i;
      const avail = modelsList.findIndex((m) => m.available !== false);
      return avail >= 0 ? avail : (i >= 0 ? i : 0);
    };
    // Ultra runs the 31B whatever is picked here, so under Ultra the row shows
    // that one model, locked, instead of a choice that would do nothing.
    let ultra = settings.current.perfMode === 'ultra';
    const render = (): void => {
      if (ultra && settings.current.dialogueModel !== 'custom') {
        select.textContent = '';
        const opt = el('option', undefined, 'Deep (31B)');
        opt.value = '31b';
        select.append(opt);
        select.value = '31b';
        select.disabled = true;
        hint.textContent = 'Ultra always uses the 31B model. Pick another performance mode to choose Full or Fast.';
        return;
      }
      if (select.options.length !== modelsList.length || select.value === '31b') {
        populateOptions(modelsList);
      }
      const cur = modelsList[idx()];
      if (cur) select.value = cur.id;
      select.disabled = this.llmBusy;
      hint.textContent = hintFor(cur?.id ?? '26b');
    };
    render();
    this.syncModelRowToTier = (tier: string): void => {
      ultra = tier === 'ultra';
      render();
    };

    void this.mm.ctx.api
      .getPerfMode()
      .then((info) => {
        if (info.llm && info.llm !== 'local') {
          row.style.display = 'none';
          return;
        }
        if (info.models && info.models.length > 0) {
          populateOptions(info.models);
        }
        if (info.model) {
          const found = modelsList.find((m) => m.id === info.model);
          if (found) {
            saveSettings({ dialogueModel: found.id as DialogueModelId });
          }
        }
        render();
      })
      .catch(() => {
        /* backend not up yet — the static hints stand */
      });

    select.addEventListener('change', () => {
      if (this.llmBusy || (ultra && settings.current.dialogueModel !== 'custom')) {
        render(); // ignore mid-reload (or locked) changes; snap back
        return;
      }
      const pick = modelsList.find((m) => m.id === select.value) ?? modelsList[0];
      this.llmBusy = true;
      select.disabled = true;
      saveSettings({ dialogueModel: pick.id as DialogueModelId });
      hint.textContent = 'Reloading the model... this takes ~30-60s.';
      void this.mm.ctx.api
        .setDialogueModel(pick.id)
        .then((res) => {
          const appliedId = res.model ?? pick.id;
          const applied = modelsList.find((m) => m.id === appliedId);
          if (applied) saveSettings({ dialogueModel: applied.id as DialogueModelId });
          render();
          hint.textContent = `${hintFor(applied?.id ?? pick.id)} - applied`;
        })
        .catch((e: unknown) => {
          const detail = (e as { detail?: unknown } | null)?.detail;
          hint.textContent = `Could not apply - ${typeof detail === 'string' ? detail : 'the model failed to reload'}`;
        })
        .finally(() => {
          this.llmBusy = false;
          render();
        });
    });
    return row;
  }
}
