import { expect, test } from '@playwright/test';
import { palletPropName } from '../src/sim/palletStow';
import { lastKnownHour, noteClock } from '../src/core/timeBus';

/**
 * Pure unit tests (no browser): the attendant's pallet is a tidy roll by
 * day and a bed by night, and the client's clock memory parses whatever
 * time text the server hands it.
 */

test.describe('palletPropName', () => {
  test('by day the pallet is rolled and kept', () => {
    expect(palletPropName('Straw Pallet', 6)).toBe('Straw Pallet (rolled)');
    expect(palletPropName('Straw Pallet', 13)).toBe('Straw Pallet (rolled)');
    expect(palletPropName('Straw Pallet', 20)).toBe('Straw Pallet (rolled)');
  });

  test('at night it is laid out for sleep', () => {
    expect(palletPropName('Straw Pallet', 21)).toBe('Straw Pallet');
    expect(palletPropName('Straw Pallet', 0)).toBe('Straw Pallet');
    expect(palletPropName('Straw Pallet', 5)).toBe('Straw Pallet');
  });

  test('an unknown hour assumes day (a cold first paint)', () => {
    expect(palletPropName('Straw Pallet', null)).toBe('Straw Pallet (rolled)');
  });

  test('every other prop keeps its own name at any hour', () => {
    expect(palletPropName("Lord's Bed", 13)).toBe("Lord's Bed");
    expect(palletPropName('Bedroll', 13)).toBe('Bedroll');
    expect(palletPropName('Hearth', 2)).toBe('Hearth');
  });
});

test.describe('noteClock', () => {
  test('reads the HUD dialect ("01:12 PM") and 24h alike', () => {
    noteClock('01:12 PM');
    expect(lastKnownHour()).toBe(13);
    noteClock('08:05 AM');
    expect(lastKnownHour()).toBe(8);
    noteClock('17:40');
    expect(lastKnownHour()).toBe(17);
  });

  test('midnight and noon land on 0 and 12', () => {
    noteClock('12:01 AM');
    expect(lastKnownHour()).toBe(0);
    noteClock('12:30 PM');
    expect(lastKnownHour()).toBe(12);
  });

  test('nonsense leaves the memory untouched', () => {
    noteClock('09:00 PM');
    noteClock('the bells toll');
    noteClock(null);
    expect(lastKnownHour()).toBe(21);
  });
});
