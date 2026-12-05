"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Card, ErrorBox, Loading } from "@/components/ui";
import { api, type Review } from "@/lib/api";
import { money, pct, signedPct } from "@/lib/format";

const usd = (x: number) => `$${x.toFixed(2)}`;
const monthName = (m: string) => new Date(`${m}-01T00:00:00Z`).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
const STRATEGY: Record<string, string> = {
  reference: "Line Lab singles", manual: "Manual", combo: "Bet Builders", ai_big_acca: "AI big accas", ai_short_acca: "AI short accas",
  model_and_reference: "Value board (model + sharp)", model: "Value board (model)", model_no_disagree: "Value board (model, filtered)",
};
const KIND: Record<string, string> = { window: "Scheduled", extra: "Extra (near misses)", close: "Closing", other: "Other" };
const tone = (v: number | null) => (v === null ? "text-muted" : v >= 0 ? "text-pos" : "text-neg");

function Words({ lines }: { lines: string[] }) {
  return <ul className="mt-3 space-y-1 text-xs text-muted">{lines.map((w) => <li key={w}>{w}</li>)}</ul>;
}

function Bets({ r, cur }: { r: Review; cur: string }) {
  const rows = r.bets.by_strategy;
  return (
    <Card title="Your bets">
      {rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted">
              <tr>{["Strategy", "Bets", "Won · lost · void · open", "Staked", "Profit", "ROI", "CLV", "Beat close"].map((h) => <th key={h} className="px-2 py-1">{h}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((s) => (
                <tr key={s.strategy} className="border-t border-line">
                  <td className="px-2 py-1.5">{STRATEGY[s.strategy] ?? s.strategy} {s.estimated && <Badge tone="accent">estimated CLV</Badge>}</td>
                  <td className="num px-2 py-1.5">{s.bets}</td>
                  <td className="num px-2 py-1.5">{s.won} · {s.lost} · {s.void} · {s.open}</td>
                  <td className="num px-2 py-1.5">{money(s.staked, cur)}</td>
                  <td className={`num px-2 py-1.5 ${tone(s.pnl)}`}>{money(s.pnl, cur)}</td>
                  <td className={`num px-2 py-1.5 ${tone(s.roi)}`}>{signedPct(s.roi)}</td>
                  <td className={`num px-2 py-1.5 ${tone(s.avg_clv)}`}>{signedPct(s.avg_clv, 2)} <span className="text-xs text-muted">({s.with_clv})</span></td>
                  <td className="num px-2 py-1.5">{pct(s.beat_close, 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Words lines={r.bets.words} />
    </Card>
  );
}

function Paper({ r }: { r: Review }) {
  const p = r.paper;
  return (
    <Card title="Paper suggestions (Line Lab, not bet)">
      {p.saved > 0 && (
        <div className="num flex flex-wrap gap-x-6 gap-y-1 text-sm">
          <span>{p.saved} saved</span>
          <span>{p.won} won of {p.settled} settled</span>
          <span>CLV <span className={tone(p.avg_clv)}>{signedPct(p.avg_clv, 2)}</span> <span className="text-muted">({p.with_clv} with a close, {pct(p.beat_close, 0)} beat it)</span></span>
          <span>Profit at 1 unit: <span className={tone(p.profit)}>{p.profit.toFixed(2)}</span></span>
        </div>
      )}
      <Words lines={p.words} />
    </Card>
  );
}

function Ai({ r }: { r: Review }) {
  const a = r.ai;
  return (
    <Card title="AI accas">
      {a.runs > 0 && (
        <>
          <p className="num text-sm">{a.runs} runs{a.failed > 0 && ` (${a.failed} without suggestions)`} · cost {usd(a.cost_usd)}</p>
          {a.by_kind.length > 0 && (
            <table className="mt-2 text-sm">
              <thead className="text-left text-xs text-muted">
                <tr>{["", "Suggested", "Won of settled", "AI expected", "Pinnacle expected", "Profit at 1 unit"].map((h) => <th key={h} className="px-2 py-1">{h}</th>)}</tr>
              </thead>
              <tbody>
                {a.by_kind.map((k) => (
                  <tr key={k.kind} className="border-t border-line">
                    <td className="px-2 py-1.5">{k.kind === "big" ? "Big" : "Short"}</td>
                    <td className="num px-2 py-1.5">{k.suggested}</td>
                    <td className="num px-2 py-1.5">{k.won} of {k.settled}</td>
                    <td className="num px-2 py-1.5">{k.ai_expected.toFixed(1)}</td>
                    <td className="num px-2 py-1.5 text-ref">{k.sharp_expected.toFixed(1)}</td>
                    <td className={`num px-2 py-1.5 ${tone(k.profit)}`}>{k.profit.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="mt-2 text-xs text-muted">Counts every suggestion, whether or not you bet it. Accas with legs you price have no profit figure.</p>
        </>
      )}
      <Words lines={a.words} />
    </Card>
  );
}

function Costs({ r }: { r: Review }) {
  const c = r.costs;
  const share = c.odds_used / c.odds_budget;
  return (
    <Card title="Credits and spend">
      <div className="num flex flex-wrap gap-x-6 gap-y-1 text-sm">
        <span>Odds credits: {c.odds_used} of {c.odds_budget} <span className={share >= 0.8 ? "text-warn" : "text-muted"}>({pct(share, 0)})</span></span>
        <span>AI: {usd(c.ai_spent_usd)} of {usd(c.ai_cap_usd)}</span>
      </div>
      {c.by_kind.length > 0 && (
        <p className="num mt-1 text-xs text-muted">
          {c.by_kind.map((k) => `${KIND[k.kind] ?? k.kind}: ${k.checks} checks, ${k.credits} credits`).join(" · ")}
          {c.extra_budget > 0 && ` · extra checks may use up to ${c.extra_budget} a month`}
        </p>
      )}
      {!r.complete && <p className="mt-2 text-xs text-muted">The month is {pct(r.elapsed, 0)} through, so these will grow.</p>}
    </Card>
  );
}

function Evidence({ r }: { r: Review }) {
  const e = r.evidence;
  return (
    <Card title="Evidence tests (all time)">
      {e.tests.length === 0 ? <p className="text-sm text-muted">No bets counted in any test yet.</p> : (
        <table className="text-sm">
          <thead className="text-left text-xs text-muted">
            <tr>{["Strategy", "Test", "Score now", "Highest", "Bets", "Where it stands"].map((h) => <th key={h} className="px-2 py-1">{h}</th>)}</tr>
          </thead>
          <tbody>
            {e.tests.map((t) => (
              <tr key={`${t.strategy}${t.kind}`} className="border-t border-line">
                <td className="px-2 py-1.5">{STRATEGY[t.strategy] ?? t.strategy}</td>
                <td className="px-2 py-1.5">{t.kind === "clv" ? "Beats the close" : "Makes a profit"}</td>
                <td className="num px-2 py-1.5">{t.e.toFixed(2)}</td>
                <td className="num px-2 py-1.5">{t.peak.toFixed(2)} <span className="text-xs text-muted">of {e.threshold}</span></td>
                <td className="num px-2 py-1.5">{t.bets}</td>
                <td className="px-2 py-1.5 text-xs">{t.verdict}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Words lines={e.words} />
    </Card>
  );
}

export default function ReviewPage() {
  const months = useQuery({ queryKey: ["review-months"], queryFn: api.reviewMonths });
  const [picked, setPicked] = useState<string | null>(null);
  const month = picked ?? months.data?.[0] ?? null;
  const q = useQuery({ queryKey: ["review", month], queryFn: () => api.review(month!), enabled: month !== null });
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const cur = settings.data?.currency ?? "GBP";
  const r = q.data;
  return (
    <div className="max-w-5xl space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Monthly review</h1>
          <p className="text-sm text-muted">One month at a time, in UTC: what was bet and suggested, what it cost, and what the numbers can and cannot show yet.</p>
        </div>
        {months.data && (
          <label className="flex items-center gap-2 text-sm">
            <span className="text-muted">Month</span>
            <select value={month ?? ""} onChange={(e) => setPicked(e.target.value)} className="rounded border border-line bg-panel-2 px-2 py-1">
              {months.data.map((m) => <option key={m} value={m}>{monthName(m)}</option>)}
            </select>
          </label>
        )}
      </div>
      {months.isError ? <ErrorBox error={months.error} /> : q.isLoading || !r ? (q.isError ? <ErrorBox error={q.error} /> : <Loading />) : (
        <>
          <p className="text-sm">
            <b>{monthName(r.month)}</b>{" "}
            {r.complete ? <Badge tone="muted">complete</Badge> : <Badge tone="warn">in progress, {pct(r.elapsed, 0)} through</Badge>}
          </p>
          <Bets r={r} cur={cur} />
          <Paper r={r} />
          <Ai r={r} />
          <Costs r={r} />
          <Evidence r={r} />
        </>
      )}
    </div>
  );
}
