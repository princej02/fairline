"use client";

import { useQuery } from "@tanstack/react-query";
import { api, type EvidenceTest } from "@/lib/api";
import { Badge, Card, ErrorBox, Loading } from "./ui";

const LEFT_OUT: Record<string, string> = {
  test: "test bets",
  void: "void",
  voided_by_hand: "voided by hand",
  logged_late: "logged after kickoff",
  no_close: "no matching close",
};

/** Evidence so far: log scale from 1 to the threshold, so equal steps mean equal multiplication. */
function Score({ t }: { t: EvidenceTest }) {
  const strong = t.reached_on !== null;
  const width = Math.max(0, Math.min(1, Math.log(t.peak) / Math.log(t.threshold))) * 100;
  const out = Object.entries(t.left_out).map(([k, n]) => `${n} ${LEFT_OUT[k] ?? k}`).join(", ");
  return (
    <div className="space-y-1.5">
      <div className="text-xs text-muted">{t.kind === "clv" ? "Beats the closing price (CLV)" : "Makes a profit"}</div>
      <div className="flex items-baseline gap-3">
        <span className={`num text-2xl font-semibold ${strong ? "text-pos" : "text-text"}`}>{t.slates ? t.e.toFixed(2) : "—"}</span>
        <Badge tone={strong ? "pos" : "muted"}>{strong ? `strong evidence (reached ${t.reached_on})` : t.slates ? "not enough evidence yet" : "no data yet"}</Badge>
      </div>
      <div className="h-1.5 rounded bg-panel-2" role="progressbar" aria-label="Highest score so far" aria-valuemin={1} aria-valuemax={t.threshold} aria-valuenow={Math.min(t.peak, t.threshold)}>
        <div className={`h-full rounded ${strong ? "bg-pos" : "bg-ref"}`} style={{ width: `${width}%` }} />
      </div>
      <div className="num text-xs text-muted">
        highest {t.peak.toFixed(2)} of {t.threshold} · {t.bets} bets over {t.slates} slates{t.waiting ? ` · ${t.waiting} waiting` : ""}
      </div>
      {out && <div className="text-xs text-muted">Left out: {out}</div>}
    </div>
  );
}

export function EvidenceCard() {
  const q = useQuery({ queryKey: ["tracker-evidence"], queryFn: api.trackerEvidence });
  const groups = new Map<string, EvidenceTest[]>();
  for (const t of q.data ?? []) groups.set(`${t.strategy}|${t.rules}`, [...(groups.get(`${t.strategy}|${t.rules}`) ?? []), t]);
  return (
    <Card title="Evidence (safe to check any time)">
      {q.isLoading ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : groups.size === 0 ? (
        <p className="text-sm text-muted">No bets yet.</p>
      ) : (
        <div className="space-y-5">
          {[...groups].map(([key, tests]) => (
            <div key={key} className="space-y-2">
              <div className="text-sm">{tests[0].strategy === "paper" ? "Paper suggestions (Line Lab, not bet)" : tests[0].strategy} <span className="text-xs text-muted">rules {tests[0].rules}</span></div>
              <div className="grid gap-6 md:grid-cols-2">{tests.map((t) => <Score key={t.kind} t={t} />)}</div>
            </div>
          ))}
        </div>
      )}
      <p className="mt-4 text-xs text-muted">
        A score starts at 1. Reaching 20 is strong evidence, not proof: with no edge, the chance of ever reaching it is at most 5% per score.
        More scores mean more chances of a lucky one. Beating the close is not the same as making a profit.
        A day counts once it is over and its bets are settled.
      </p>
    </Card>
  );
}
