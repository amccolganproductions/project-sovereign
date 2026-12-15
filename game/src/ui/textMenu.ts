import { ContextMenu } from './ContextMenu';
import { copyText, getSelectionText, installTextSelect, isPointInSelection } from './textSelect';

/**
 * The game's own clipboard menu — and the end of the browser's.
 *
 * A window-level CAPTURE guard swallows every native contextmenu (nothing
 * should ever betray that this is a browser under the hood; a component's
 * stopPropagation can no longer leak it either). Text fields get a small
 * parchment menu of their own in exchange: Cut / Copy / Paste / Select all,
 * on the same ContextMenu the tiers use, so it reads as one system. Non-input
 * prose uses our CSS.highlights selection (textSelect.ts) so the browser's
 * native selection mini-menu never fires, and right-clicking a highlight
 * offers Copy via .ctx-text-menu (plus Ctrl+C).
 */
export function installTextMenu(parent: HTMLElement): void {
  installTextSelect();
  const menu = new ContextMenu(parent, 'ctx-text-menu');
  const openMenu = (): ContextMenu => menu;

  const isField = (t: EventTarget | null): t is HTMLInputElement | HTMLTextAreaElement =>
    t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement;

  window.addEventListener(
    'keydown',
    (e) => {
      if (e.altKey || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'c') return;
      if (isField(e.target) || (e.target instanceof HTMLElement && e.target.isContentEditable)) return;
      const txt = getSelectionText();
      if (!txt) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      void copyText(txt);
    },
    true,
  );

  window.addEventListener(
    'copy',
    (e) => {
      if (isField(e.target) || (e.target instanceof HTMLElement && e.target.isContentEditable)) return;
      const txt = getSelectionText();
      if (!txt) return;
      e.clipboardData?.setData('text/plain', txt);
      e.preventDefault();
    },
    true,
  );

  window.addEventListener(
    'contextmenu',
    (e) => {
      e.preventDefault();
      const t = e.target;
      const field = isField(t) ? t : null;
      if (!field) {
        if (t instanceof HTMLElement && t.id === 'renderCanvas') return;
        const txt = getSelectionText();
        if (!txt || !isPointInSelection(e.clientX, e.clientY)) return;
        e.stopPropagation();
        openMenu().show(e.clientX, e.clientY, null, [
          { label: 'Copy', action: () => void copyText(txt) },
        ]);
        return;
      }

      const start = field.selectionStart ?? 0;
      const end = field.selectionEnd ?? start;
      const sel = field.value.slice(start, end);
      const writable = !field.readOnly && !field.disabled;

      const refocus = (): void => {
        field.focus();
        try {
          field.setSelectionRange(start, end);
        } catch {
          /* number-ish inputs refuse ranges — the caret will do */
        }
      };
      const copySel = async (): Promise<void> => {
        refocus();
        try {
          await navigator.clipboard.writeText(sel);
        } catch {
          document.execCommand('copy');
        }
      };
      const edited = (): void => {
        field.dispatchEvent(new Event('input', { bubbles: true }));
      };

      const items: { label: string; action: () => void }[] = [];
      if (sel && writable) {
        items.push({
          label: 'Cut',
          action: () =>
            void copySel().then(() => {
              try {
                field.setRangeText('', start, end, 'end');
                edited();
              } catch {
                /* unselectable input kind */
              }
            }),
        });
      }
      if (sel) items.push({ label: 'Copy', action: () => void copySel() });
      if (writable) {
        items.push({
          label: 'Paste',
          action: () =>
            void (async () => {
              refocus();
              try {
                const txt = await navigator.clipboard.readText();
                if (!txt) return;
                field.setRangeText(txt, start, end, 'end');
                edited();
              } catch {
                document.execCommand('paste');
              }
            })(),
        });
      }
      if (field.value) {
        items.push({
          label: 'Select all',
          action: () => {
            field.focus();
            field.select();
          },
        });
      }
      if (items.length === 0) return;
      openMenu().show(e.clientX, e.clientY, null, items);
    },
    true,
  );
}
