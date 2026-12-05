import assert from "node:assert/strict";
import { test } from "node:test";
import { KEEP_MS, markSeen, pickAlerts, type AlertSuggestion } from "./alerts.ts";

const NOW = Date.parse("2026-12-12T13:00:00Z");
const min = (m: number) => new Date(NOW - m * 60_000).toISOString();

const s = (over: Partial<AlertSuggestion> = {}): AlertSuggestion => ({
  event_id: 1, label: "A v B", starts_at: "2026-12-12T15:00:00Z", market: "1X2", line: null, selection: "home",
  bookmaker: "williamhill", price: 2.3, ev: 0.04, polled_at: min(2), ...over,
});

test("a new suggestion with a fresh price alerts once", () => {
  const first = pickAlerts([s()], {}, NOW, 5);
  assert.equal(first.alert.length, 1);
  const again = pickAlerts([s({ polled_at: min(0), bookmaker: "bet365", price: 2.4 })], first.seen, NOW + 60_000, 5);
  assert.equal(again.alert.length, 0); // a later check or another book is the same suggestion
});

test("an old price never alerts, but the same suggestion can alert later on a fresh one", () => {
  const old = pickAlerts([s({ polled_at: min(12) })], {}, NOW, 5);
  assert.equal(old.alert.length, 0);
  assert.equal(pickAlerts([s({ polled_at: min(1) })], old.seen, NOW, 5).alert.length, 1);
});

test("other selections and lines are separate suggestions", () => {
  const { alert } = pickAlerts([s(), s({ selection: "away" }), s({ market: "OU", line: 2.5, selection: "over" })], {}, NOW, 5);
  assert.equal(alert.length, 3);
});

test("nothing after kickoff", () => {
  assert.equal(pickAlerts([s({ starts_at: min(1) })], {}, NOW, 5).alert.length, 0);
});

test("what is on screen when alerts start is not alerted", () => {
  const seen = markSeen([s()], {}, NOW);
  assert.equal(pickAlerts([s(), s({ event_id: 2 })], seen, NOW, 5).alert.map((x) => x.event_id).join(), "2");
});

test("memory is kept for a few days, then dropped", () => {
  const seen = markSeen([s()], {}, NOW - KEEP_MS - 1);
  assert.deepEqual(pickAlerts([], seen, NOW, 5).seen, {});
});
