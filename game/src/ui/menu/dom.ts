/** Tiny DOM builders for the menu layer — createElement with less ceremony. */

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

/** A menu button with an optional small subtitle line under the label. */
export function btn(className: string, label: string, subtitle?: string): HTMLButtonElement {
  const b = el('button', className);
  b.type = 'button';
  b.append(el('span', 'mm-btn-label', label));
  if (subtitle) b.append(el('span', 'mm-btn-sub', subtitle));
  return b;
}

/**
 * Two-tap confirm: the first click arms the button, the second fires it.
 *
 * TWO THINGS WERE WRONG WITH THE FIRST VERSION, and they were the same thing.
 *
 * It replaced the button's own label with the whole question — "Unsaved
 * progress is lost — restore?" is thirty-four characters in a button sized
 * for "Restore", so the armed row burst its width, shoved Delete off the end
 * and put a horizontal scrollbar under the save list. And it disarmed itself
 * on a FOUR-SECOND TIMER, so a player who read the question rather than
 * reflexively clicking it watched the buttons vanish: "if you don't click
 * anything within 5 seconds, the restore and delete button disappear. Just a
 * simple back button would suffice."
 *
 * So: the question goes to the TITLE and to a short "Confirm" label, a Back
 * button appears beside it, and nothing expires. The choice waits.
 */
export function armToConfirm(b: HTMLButtonElement, armedLabel: string, onConfirm: () => void): void {
  let armed = false;
  const original = b.innerHTML;
  const originalTitle = b.title;
  const back = el('button', 'mm-btn mm-confirm-back') as HTMLButtonElement;
  back.type = 'button';
  back.append(el('span', 'mm-btn-label', 'Back'));
  back.style.display = 'none';

  const disarm = (): void => {
    armed = false;
    b.classList.remove('mm-confirm');
    b.innerHTML = original;
    b.title = originalTitle;
    back.style.display = 'none';
  };
  back.addEventListener('click', (e) => {
    e.stopPropagation();
    disarm();
  });

  b.addEventListener('click', () => {
    if (!armed) {
      armed = true;
      b.classList.add('mm-confirm');
      b.innerHTML = '';
      b.append(el('span', 'mm-btn-label', 'Confirm'));
      // The full question, where a long string costs no layout.
      b.title = armedLabel;
      if (!back.isConnected) b.after(back);
      back.style.display = '';
      return;
    }
    disarm();
    onConfirm();
  });
}
