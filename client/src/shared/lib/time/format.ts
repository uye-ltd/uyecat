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

const UNITS: readonly (readonly [seconds: number, one: string, many: string])[] = [
  [86_400, 'day', 'days'],
  [3600, 'h', 'h'],
  [60, 'min', 'min'],
];

/** A length of time, rounded up to the largest unit that fits: "22 min", "2 days". */
export function formatDuration(seconds: number): string {
  const unit = UNITS.find(([size]) => seconds >= size);
  if (unit === undefined) {
    return 'under a minute';
  }
  const [size, one, many] = unit;
  const amount = Math.ceil(seconds / size);
  return `${formatCount(amount)} ${amount === 1 ? one : many}`;
}

const BYTE_UNITS = ['B', 'kB', 'MB', 'GB', 'TB'] as const;

/** A size on disk: "11.4 GB". */
export function formatBytes(bytes: number): string {
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < BYTE_UNITS.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return `${value.toFixed(unit === 0 || value >= 100 ? 0 : 1)} ${BYTE_UNITS[unit] ?? 'B'}`;
}

const compact = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 1,
});

/** A count where there is little room: "9.8k", "127k". */
export function formatCompact(value: number): string {
  return compact.format(value).replace('K', 'k');
}

const shortDay = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' });
const shortFullDay = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
});

/** A date without its time, for a cell: "3 Dec", with the year when it is another one. */
export function formatDay(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  return (date.getFullYear() === now.getFullYear() ? shortDay : shortFullDay).format(date);
}

const two = (value: number) => String(value).padStart(2, '0');

/** The length of a track: "4:05", "1:02:03"; a dash where the source gave none. */
export function formatLength(milliseconds: number | null): string {
  if (milliseconds === null) {
    return '–';
  }
  const seconds = Math.round(milliseconds / 1000);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const rest = two(seconds % 60);
  return hours > 0 ? `${String(hours)}:${two(minutes)}:${rest}` : `${String(minutes)}:${rest}`;
}
