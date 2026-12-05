/**
 * P3.2 alerts: a browser notification when Line Lab shows a fresh suggestion.
 *
 * - One per suggestion: a match, market, line and selection is alerted once, whatever later checks
 *   or other books show for it. Remembered in this browser for a few days.
 * - None for old prices: only a price checked under `fresh_minutes` ago alerts.
 * - Suggestions already on screen when alerts are turned on are not alerted.
 *
 * Pure functions here, so the rules can be tested with `node --test`; the page wires them up.
 */

export interface AlertSuggestion {
  event_id: number;
  label: string;
  starts_at: string;
  market: string;
  line: number | null;
  selection: string;
  bookmaker: string;
  price: number;
  ev: number;
  polled_at: string;
}

/** key -> when it was first seen (ms) */
export type Seen = Record<string, number>;

export const KEEP_MS = 4 * 24 * 3600_000;

export const alertKey = (s: Pick<AlertSuggestion, "event_id" | "market" | "line" | "selection">) =>
  `${s.event_id}:${s.market}:${s.line ?? ""}:${s.selection}`;

/** Suggestions to alert now, and the updated memory. Old entries are dropped. */
export function pickAlerts<T extends AlertSuggestion>(
  shown: T[],
  seen: Seen,
  now: number,
  freshMinutes: number,
): { alert: T[]; seen: Seen } {
  const next: Seen = {};
  for (const [k, at] of Object.entries(seen)) if (now - at < KEEP_MS) next[k] = at;
  const alert: T[] = [];
  for (const s of shown) {
    const k = alertKey(s);
    if (k in next) continue;
    if (Date.parse(s.starts_at) <= now) continue;
    if (now - Date.parse(s.polled_at) >= freshMinutes * 60_000) continue; // old price: never alert, try again on a fresh one
    next[k] = now;
    alert.push(s);
  }
  return { alert, seen: next };
}

/** Mark everything on screen as seen without alerting (when alerts are turned on). */
export function markSeen(shown: AlertSuggestion[], seen: Seen, now: number): Seen {
  const next = { ...seen };
  for (const s of shown) next[alertKey(s)] ??= now;
  return next;
}
