"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";
import { alertKey, markSeen, pickAlerts, type AlertSuggestion, type Seen } from "@/lib/alerts";
import { book, kickoff, odds, selectionLabel, signedPct } from "@/lib/format";

const ON_KEY = "fairline.alerts.on";
const SEEN_KEY = "fairline.alerts.seen";

type State = "unsupported" | "blocked" | "off" | "on";

const listeners = new Set<() => void>();
const notify = () => listeners.forEach((l) => l());

function subscribe(l: () => void) {
  listeners.add(l);
  window.addEventListener("storage", l);
  return () => {
    listeners.delete(l);
    window.removeEventListener("storage", l);
  };
}

function snapshot(): State {
  if (typeof Notification === "undefined") return "unsupported";
  if (Notification.permission === "denied") return "blocked";
  return Notification.permission === "granted" && localStorage.getItem(ON_KEY) === "1" ? "on" : "off";
}

function readSeen(): Seen {
  try {
    return JSON.parse(localStorage.getItem(SEEN_KEY) ?? "{}") as Seen;
  } catch {
    return {};
  }
}

const writeSeen = (s: Seen) => localStorage.setItem(SEEN_KEY, JSON.stringify(s));

/** Whether alerts are on in this browser. Server render: "off". */
export function useAlertState(): State {
  return useSyncExternalStore(subscribe, snapshot, () => "off");
}

/**
 * Sends a notification for each new fresh suggestion while alerts are on (rules in lib/alerts.ts).
 * `shown` is what the page shows now; `now` is server time.
 */
export function useSuggestionAlerts(shown: AlertSuggestion[] | undefined, now: number, freshMinutes: number) {
  const state = useAlertState();
  const primed = useRef(false);
  useEffect(() => {
    if (state !== "on" || !shown || !now) {
      primed.current = false;
      return;
    }
    if (!primed.current) {
      // what is on screen when alerts start (or the page opens) is already in front of you
      writeSeen(markSeen(shown, readSeen(), now));
      primed.current = true;
      return;
    }
    const { alert, seen } = pickAlerts(shown, readSeen(), now, freshMinutes);
    writeSeen(seen);
    for (const s of alert) {
      const n = new Notification(`${s.label}: ${selectionLabel(s.market as "1X2" | "OU", s.selection, s.line)} at ${odds(s.price)}`, {
        body: `${book(s.bookmaker)}, ${signedPct(s.ev)} against the sharp price. Kick-off ${kickoff(s.starts_at)}. Check the price is still there.`,
        tag: alertKey(s), // the browser shows one per suggestion even across tabs
      });
      n.onclick = () => {
        window.focus();
        n.close();
      };
    }
  }, [state, shown, now, freshMinutes]);
  return state;
}

/** The on/off switch for the Line Lab page. */
export function AlertToggle() {
  const state = useAlertState();
  if (state === "unsupported") return <span className="text-xs text-muted">This browser can&apos;t show notifications.</span>;
  if (state === "blocked")
    return <span className="text-xs text-muted">Notifications are blocked for this site. Allow them in the browser&apos;s site settings to use alerts.</span>;
  const turnOn = async () => {
    if ((await Notification.requestPermission()) === "granted") localStorage.setItem(ON_KEY, "1");
    notify();
  };
  const turnOff = () => {
    localStorage.removeItem(ON_KEY);
    notify();
  };
  return (
    <span className="flex flex-wrap items-center gap-2 text-xs">
      <button onClick={state === "on" ? turnOff : turnOn} aria-pressed={state === "on"} className="rounded border border-line px-2 py-1 hover:bg-panel-2">
        {state === "on" ? "Alerts on" : "Turn on alerts"}
      </button>
      <span className="text-muted">
        {state === "on"
          ? "A notification for each new suggestion with a fresh price, while this page is open (it can be in a background tab)."
          : "Get a browser notification when a new suggestion appears while this page is open."}
      </span>
    </span>
  );
}
