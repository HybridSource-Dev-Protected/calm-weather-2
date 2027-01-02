export function formatPercent(v: number | null | undefined, decimals = 1): string {
  if (v == null || !isFinite(v)) return '--';
  const pct = v <= 1 ? v * 100 : v;
  return `${pct.toFixed(decimals)}%`;
}

export function formatTimestamp(ts: string): string {
  const date = new Date(ts);
  if (isNaN(date.getTime())) return ts;
  return date.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZoneName: 'short',
  });
}

/**
 * Compact wall-clock time with timezone short name, e.g. "2:30 PM CDT".
 * Omits the date — used in card/list contexts where relative time provides
 * recency and the clock time gives the user a concrete anchor.
 */
export function formatWallClock(ts: string): string {
  const date = new Date(ts);
  if (isNaN(date.getTime())) return ts;
  return date.toLocaleString('en-US', {
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  });
}

export function formatRelative(ts: string): string {
  const date = new Date(ts);
  if (isNaN(date.getTime())) return ts;

  const now = Date.now();
  const diff = now - date.getTime();
  const seconds = Math.floor(diff / 1000);
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);

  if (seconds < 60) return 'just now';
  if (minutes < 60) return `${minutes}m ago`;
  if (hours < 24) return `${hours}h ago`;
  return `${days}d ago`;
}

export function formatLatLon(lat: number, lon: number): string {
  const latDir = lat >= 0 ? 'N' : 'S';
  const lonDir = lon >= 0 ? 'E' : 'W';
  return `${Math.abs(lat).toFixed(2)}°${latDir}, ${Math.abs(lon).toFixed(2)}°${lonDir}`;
}

export function kmToMiles(km: number): number {
  return km * 0.621371;
}

export function formatMiles(km: number, decimals = 1): string {
  return `${kmToMiles(km).toFixed(decimals)} mi`;
}

export function formatWindShear(kt: number): string {
  return `${kt.toFixed(0)} kt`;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

export function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}
