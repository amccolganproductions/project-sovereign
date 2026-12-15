/**
 * The book's pages, in reading order. One file per page, owned by one
 * builder each; this list is the only place that knows the order.
 */
import type { Page } from '../types';
import { realmPage } from './realm';
import { faithPage } from './faith';
import { lordPage } from './lord';
import { consortPage } from './consort';
import { householdPage } from './household';
import { familyPage } from './family';
import { kinPage } from './kin';
import { soulPage } from './soul';
import { bodyPage } from './body';
import { tastesPage } from './tastes';
import { sealPage } from './seal';

export const PAGES: readonly Page[] = [
  realmPage,
  faithPage,
  lordPage,
  consortPage,
  householdPage,
  familyPage,
  kinPage,
  soulPage,
  bodyPage,
  tastesPage,
  sealPage,
];
