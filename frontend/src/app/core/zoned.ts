/** Wall-clock times in a location's own time zone (truck stops are planned in the truck's local time, whatever the
 *  time zone of the browser used to enter them). */

function parts(d: Date, tz: string): Record<string, number> {
  const out: Record<string, number> = {};
  for (const p of new Intl.DateTimeFormat('en-CA', { timeZone: tz, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit' }).formatToParts(d)) {
    if (p.type !== 'literal') out[p.type] = Number(p.value);
  }
  return out;
}

/** How far the zone is ahead of UTC at that instant, in ms. */
function offset(d: Date, tz: string): number {
  const p = parts(d, tz);
  return Date.UTC(p['year'], p['month'] - 1, p['day'], p['hour'] % 24, p['minute'], p['second']) - Math.floor(d.getTime() / 1000) * 1000;
}

/** "2026-12-24" + "11:30" in the zone, as an ISO instant. */
export function zonedToIso(date: string, time: string, tz: string): string {
  const [y, m, d] = date.split('-').map(Number);
  const [h, mi] = time.split(':').map(Number);
  const wall = Date.UTC(y, m - 1, d, h, mi);
  let t = wall - offset(new Date(wall), tz);
  t = wall - offset(new Date(t), tz);  // second pass settles daylight-saving changes
  return new Date(t).toISOString();
}

/** An instant as the zone's local date ("YYYY-MM-DD") and time ("HH:MM"). */
export function isoToZoned(iso: string, tz: string): { date: string; time: string } {
  const p = parts(new Date(iso), tz);
  const pad = (n: number) => String(n).padStart(2, '0');
  return { date: `${p['year']}-${pad(p['month'])}-${pad(p['day'])}`, time: `${pad(p['hour'] % 24)}:${pad(p['minute'])}` };
}

export function zonedText(iso: string, tz: string, opts: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: tz, ...opts }).format(new Date(iso));
}
