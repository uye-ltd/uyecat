/** A value as typed, as the API takes it: null lifts a limit, undefined is not a whole number. */
export function parseValue(text: string): number | null | undefined {
  const trimmed = text.trim();
  if (trimmed === '') {
    return null;
  }
  return /^-?\d{1,9}$/.test(trimmed) ? Number(trimmed) : undefined;
}

export const valueText = (value: number | null): string => (value === null ? '' : String(value));
