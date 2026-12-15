/**
 * The Seal's charter — the old Review's five summary blocks (World, Ruler,
 * House, Soul, Appearance), word for word as the six-step wizard printed them
 * (WorldWizard.renderReview at d8d72fd), plus one line the book added: who
 * each chosen child is by. A line whose question moved to another part of the
 * book (capital, country style, scandal → the Realm; inclination → the Tastes;
 * the marks of birth → the Body; wealth rides the Lord's line) is printed in
 * that part's block, so Amend always opens the page that asks it.
 *
 * Each block names the book pages that now hold its answers, so the Seal can
 * offer an Amend link to each. Pure: reads the draft and the options only.
 */
import type { NewWorldRequest, WizardOptions } from '../../../net/WorldsAPI';
import { lookCtx, lookSummary } from '../appearance';
import { childParentLabel, getChildParent } from '../kinAges';
import { kinLedgerText } from './kinwidgets';
import type { PageGroup, PageId } from './types';

export interface CharterBlock {
  /** The folio-strip group the block sits under (World … Looks). */
  group: PageGroup;
  /** The block's name as the charter prints it. */
  label: string;
  /** The pages that hold this block's answers, in reading order. */
  pages: PageId[];
  lines: string[];
}

export function charterBlocks(d: NewWorldRequest, o: WizardOptions): CharterBlock[] {
  const p = d.player;
  const m = {
    num_counties: d.map?.num_counties ?? o.map_defaults.num_counties,
    num_duchies: d.map?.num_duchies ?? o.map_defaults.num_duchies,
    num_kingdoms: d.map?.num_kingdoms,
  };
  const kingdoms = m.num_kingdoms ?? 1;
  const tier = o.ruler_tiers.find((t) => t.id === p.ruler_tier);
  const title = tier ? (p.gender === 'Female' ? tier.female_title : tier.male_title) : p.ruler_tier;
  const marital = o.marital_statuses.find((s) => s.id === p.marital_status)?.label ?? p.marital_status;
  const religion = o.religions.find((r) => r.id === p.religion_id)?.name ?? p.religion_id;
  const wealth = o.wealth_levels.find((w) => w.id === p.starting_wealth)?.label ?? p.starting_wealth;
  const style = o.country_styles.find((c) => c.id === p.country_style)?.label ?? p.country_style;
  const scandal = o.scandal_levels?.find((s) => s.id === p.scandal_level)?.label ?? p.scandal_level;
  const preset = o.family_presets.find((f) => f.id === p.family_preset)?.label ?? p.family_preset;
  // The household rides the consort line when there is one, and stands alone
  // when there is not (a faith may keep concubines without a marriage).
  const hh = p.household ?? { extra_wives: 0, concubines: 0 };
  // Chosen kin ages print as chosen, "Random" where fate rolls them (C6).
  const ageTxt = (v: number | null | undefined): string => (v == null ? 'Random' : String(v));
  const agesTxt = (arr: (number | null)[] | undefined, n: number): string =>
    Array.from({ length: n }, (_, i) => ageTxt(arr?.[i])).join(', ');
  const wivesTail = hh.extra_wives > 0
    ? `, ${hh.extra_wives} further ${hh.extra_wives > 1 ? 'wives' : 'wife'} (${agesTxt(hh.wife_ages, hh.extra_wives)})` : '';
  const concubineTail = hh.concubines > 0
    ? `, ${hh.concubines} concubine${hh.concubines > 1 ? 's' : ''} (${agesTxt(hh.concubine_ages, hh.concubines)})` : '';
  const fc = p.family_custom;
  const kinAgeLine = [
    `father ${fc.father ? '' : '(dead, would be) '}${ageTxt(fc.father_age)}`,
    `mother ${fc.mother ? '' : '(dead, would be) '}${ageTxt(fc.mother_age)}`,
    fc.twin && fc.twin !== 'none' ? `twin ${p.age}` : null,
    fc.brothers ? `brothers ${agesTxt(fc.brother_ages, fc.brothers)}` : null,
    fc.sisters ? `sisters ${agesTxt(fc.sister_ages, fc.sisters)}` : null,
    fc.children ? `children ${agesTxt(fc.child_ages, fc.children)}` : null,
  ].filter(Boolean).join(' · ');

  // NEW in the book: who each chosen child is by (Fate is left unsaid), and
  // whether the lover's child is known.
  const byLine = (() => {
    if (p.family_preset !== 'custom' || !fc.children) return null;
    const known = fc.lover_child_known;
    const bits: string[] = [];
    for (let i = 0; i < fc.children; i++) {
      const w = getChildParent(p, i);
      if (w == null) continue;
      const tail = w === 'lover' ? ` (${known === 'secret' ? 'secret' : known === 'public' ? 'public' : 'secret or public by fate'})` : '';
      bits.push(`Child ${i + 1} ${childParentLabel(p, w)}${tail}`);
    }
    return bits.length ? `By: ${bits.join(' · ')}` : null;
  })();

  // The book moved some of the old steps' questions to other parts (the
  // capital, country style and scandal to the Realm; the inclination to the
  // Tastes; the marks of birth to the Body's Marks leaf), so each old line is
  // printed in the block of the part that now asks it — an Amend link always
  // opens the page that holds the words.
  const inclination = o.sexualities.find((s) => s.id === p.sexuality)?.label ?? p.sexuality;
  // The Looks block: the Body's lines (appearance, then the marks of birth),
  // then the Tastes' (lookSummary's own "Tastes:" line, the inclination).
  const looks = lookSummary(lookCtx(p, o), o);
  const tastesAt = looks.findIndex((l) => l.startsWith('Tastes: '));
  const marks = p.physical_traits.length > 0
    ? `Marks of birth: ${p.physical_traits.join(' · ')}`
    : 'marks of birth — fate decides';
  looks.splice(tastesAt < 0 ? looks.length : tastesAt, 0, marks);
  return [
    {
      group: 'World',
      label: 'World',
      pages: ['realm'],
      lines: [
        d.world_name || '(unnamed)',
        `${m.num_counties} counties · ${m.num_duchies} duchies · ${kingdoms} ${kingdoms === 1 ? 'kingdom' : 'kingdoms'}`,
        `Capital: ${p.capital_name || '(unnamed)'}`,
        `${style} · ${scandal} scandal`,
      ],
    },
    {
      group: 'Ruler',
      label: 'Ruler',
      pages: ['faith', 'lord', 'consort', 'household'],
      lines: [
        `${title} ${p.first_name || '(unnamed)'}, ${p.age} — ${p.gender} · ${wealth}`,
        `${marital} · ${religion}`,
        ...(p.marital_status === 'married'
          ? [`Consort: ${p.spouse.first_name || 'fate names them'}, ${ageTxt(p.spouse.age)}${wivesTail}${concubineTail}`]
          : hh.concubines > 0
            ? [`Concubines: ${hh.concubines} (${agesTxt(hh.concubine_ages, hh.concubines)})`]
            : []),
        `Realm faith: ${o.realm_religions.find((r) => r.id === p.realm_religion_id)?.name ?? p.realm_religion_id}`,
        `World faiths: ${o.world_faith_mixes?.find((x) => x.id === (d.world_faith_mix ?? 'historical'))?.label ?? 'Historical'}`,
      ],
    },
    {
      group: 'House',
      label: 'House',
      pages: ['family', 'kin'],
      lines: [
        p.dynasty ? `House ${p.dynasty}` : `House of ${p.capital_name || 'the capital'} (from the capital)`,
        // The Kin page's own ledger words (kinwidgets.kinLedgerText): a dead
        // parent reads "father dead", never left out.
        p.family_preset === 'custom' ? `Kin: ${kinLedgerText(fc)}` : `Kin: ${preset}`,
        ...(p.family_preset === 'custom' ? [`Ages: ${kinAgeLine}`] : []),
        ...(byLine ? [byLine] : []),
      ],
    },
    {
      group: 'Soul',
      label: 'Soul',
      pages: ['soul'],
      lines: [
        p.traits.length > 0 ? p.traits.join(' · ') : 'soul — fate rolls three',
        ...(p.hidden_traits.length > 0 ? [`secrets: ${p.hidden_traits.join(' · ')}`] : []),
        ...(p.backstory.trim()
          ? [`story: “${p.backstory.trim().slice(0, 80)}${p.backstory.trim().length > 80 ? '…' : ''}”`]
          : []),
      ],
    },
    {
      group: 'Looks',
      label: 'Looks',
      pages: ['body', 'tastes'],
      lines: [...looks, `Inclination: ${inclination}`],
    },
  ];
}
