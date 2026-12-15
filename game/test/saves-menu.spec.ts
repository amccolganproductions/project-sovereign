import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootToMenu, OUT } from './helpers';

/**
 * THE ARCHIVE, FROM THE FRONT DOOR.
 *
 * Three faults reported together, all in one screen:
 *
 *   · a world's saves could only be reached from the pause menu of that world
 *     once it was open, so loading an older chronicle meant entering the
 *     newest state first and then undoing it;
 *   · the save card was 420px wide and a row carries a typed name, a
 *     real-world stamp, a game date AND two buttons, so it burst sideways and
 *     put a horizontal scrollbar under the list;
 *   · arming Restore replaced its label with "Unsaved progress is lost —
 *     restore?" (34 characters in a button sized for 7) and disarmed itself on
 *     a four-second timer, so reading the question made the buttons vanish.
 *
 * Run with: $env:PROBE='1'; npx playwright test saves-menu
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('a world archive opens from the front menu, fits, and waits', async ({ page }) => {
  test.setTimeout(120_000);
  await bootToMenu(page);
  await page.waitForTimeout(1200);

  await page.click('.mm-load');
  await page.waitForSelector('.mm-row');

  const saves = page.getByRole('button', { name: 'Saves' }).first();
  test.skip(!(await saves.count()), 'no ready world in this backend');
  await saves.click();
  await page.waitForSelector('.mm-saves-list');
  await page.waitForTimeout(800);
  await page.screenshot({ path: path.join(OUT, 'saves-a-list.png') });

  // THE CARD MUST NOT BURST. The list scrolls vertically; anything wider than
  // itself is the bug this spec exists for.
  const overflow = await page.locator('.mm-saves-list').evaluate((n) => {
    const e = n as HTMLElement;
    return { scroll: e.scrollWidth, client: e.clientWidth };
  });
  console.log(`[saves] list ${overflow.client}px wide, content ${overflow.scroll}px`);
  expect(overflow.scroll, 'the save list must not scroll sideways').toBeLessThanOrEqual(
    overflow.client + 1,
  );

  const rows = await page.locator('.mm-saves-list .mm-row').count();
  console.log(`[saves] ${rows} save(s) in this world's archive`);
  if (rows > 0) {
    // ARMING MUST NOT EXPIRE, AND MUST OFFER A WAY BACK.
    const restore = page.getByRole('button', { name: 'Restore' }).first();
    await restore.click();
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(OUT, 'saves-b-armed.png') });
    const backBtn = page.locator('.mm-confirm-back');
    expect(await backBtn.count(), 'an armed confirm offers a Back').toBeGreaterThan(0);

    // Six seconds — comfortably past the old four-second disarm.
    await page.waitForTimeout(6000);
    expect(
      await page.locator('.mm-confirm').count(),
      'the confirm must still be armed after six seconds',
    ).toBeGreaterThan(0);
    const stillOver = await page.locator('.mm-saves-list').evaluate((n) => {
      const e = n as HTMLElement;
      return e.scrollWidth <= e.clientWidth + 1;
    });
    expect(stillOver, 'an ARMED row must not burst the card either').toBe(true);

    await backBtn.first().click();
    await page.waitForTimeout(300);
    expect(await page.locator('.mm-confirm').count(), 'Back disarms it').toBe(0);
    await page.screenshot({ path: path.join(OUT, 'saves-c-disarmed.png') });
  }

  // And Return goes back to the world list, not to a pause menu that is not up.
  await page.getByRole('button', { name: 'Return' }).click();
  await page.waitForSelector('.mm-row');
  expect(await page.getByRole('button', { name: 'Saves' }).count()).toBeGreaterThan(0);
});

test('Load Game button on start menu opens the saves list', async ({ page }) => {
  await bootToMenu(page);
  await page.waitForTimeout(1200);

  const loadSave = page.locator('.mm-load-save');
  if (await loadSave.isEnabled()) {
    await loadSave.click();
    await page.waitForSelector('.mm-saves-list');
    await page.getByRole('button', { name: 'Return' }).click();
    await page.waitForSelector('.mm-load-save');
  }
});

