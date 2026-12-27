export const miles = (n: number) => `${n.toFixed(3)} mi`;
export const count = (n: number) => n.toLocaleString("en-US");
export const plural = (n: number, one: string, many = `${one}s`) =>
  `${count(n)} ${n === 1 ? one : many}`;

/** Dates arrive as YYYY-MM-DD and mean that day in New York, so no time zone is applied. */
export function day(iso: string, options: Intl.DateTimeFormatOptions = {}): string {
  return new Date(`${iso.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-US", {
    timeZone: "UTC",
    year: "numeric",
    month: "short",
    day: "numeric",
    ...options,
  });
}

/** "published" is either a plain date or an HTTP date, depending on the source. */
export function anyDate(text: string): string {
  const parsed = new Date(text);
  return Number.isNaN(parsed.getTime()) ? text : day(parsed.toISOString());
}

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

/** The date of a named day in the week that starts on the given Monday. */
export function dateInWeek(monday: string, name: string): string {
  const date = new Date(`${monday}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + DAYS.indexOf(name));
  return day(date.toISOString());
}

/** Seconds after midnight, grouped by hour. */
export function byHour(departures: number[]): { hour: string; minutes: string[] }[] {
  const hours = new Map<number, string[]>();
  for (const seconds of [...departures].sort((a, b) => a - b)) {
    const hour = Math.floor(seconds / 3600);
    const minute = String(Math.floor((seconds % 3600) / 60)).padStart(2, "0");
    hours.set(hour, [...(hours.get(hour) ?? []), minute]);
  }
  return [...hours].map(([hour, minutes]) => ({
    hour: `${hour % 12 || 12} ${hour < 12 ? "AM" : "PM"}`,
    minutes,
  }));
}
