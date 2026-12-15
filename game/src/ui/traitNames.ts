/** A paired trait name ("Beautiful/Handsome") as said of one soul: the first
 *  half for a woman, the second for a man; any other name unchanged. */
export function sexedTraitName(t: string, gender: string | null | undefined): string {
  const parts = t.split('/');
  if (parts.length !== 2) return t;
  if (gender === 'Female') return parts[0];
  if (gender === 'Male') return parts[1];
  return t;
}
