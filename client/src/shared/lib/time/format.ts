const clock = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' });
const day = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long' });
const fullDay = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
});
const count = new Intl.NumberFormat('en-US');

const DAY_MS = 86_400_000;

function dayNumber(date: Date): number {
  return Math.round(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / DAY_MS);
}

/** A moment of the API in local time: "today 09:15", "tomorrow 18:42", "23 December 22:05". */
export function formatMoment(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  const time = clock.format(date);
  const distance = dayNumber(date) - dayNumber(now);
  const near = new Map([
    [-1, 'yesterday'],
    [0, 'today'],
    [1, 'tomorrow'],
  ]).get(distance);
  if (near !== undefined) {
    return `${near} ${time}`;
  }
  const format = date.getFullYear() === now.getFullYear() ? day : fullDay;
  return `${format.format(date)} ${time}`;
}

/** A whole number with thousands separators: "127,412". */
export function formatCount(value: number): string {
  return count.format(value);
}
