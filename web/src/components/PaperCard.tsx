"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api, type PaperSummary } from "@/lib/api";
import { book, kickoff, odds, pct, selectionLabel, signedPct } from "@/lib/format";
import { Badge, Card, ErrorBox, Loading } from "./ui";

/** Every Line Lab suggestion, saved automatically and scored as a 1-unit bet. Nothing here was bet. */
export function PaperCard() {
  const q = useQuery({ queryKey: ["paper"], queryFn: api.paper, refetchInterval: 60_000 });
  const d = q.data;
  return (
    <Card title="Paper suggestions">
      <p className="mb-3 text-sm text-muted">
        Every Line Lab suggestion is saved automatically at its first price and scored like a 1-unit bet. Nothing here was bet,
        and a paper price may not have been there for long or for much: your real bets stay the true test.
      </p>
      {q.isLoading ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : d && (d.saved === 0 ? (
        <p className="text-sm text-muted">None yet. They appear when Line Lab finds a fresh price that beats Pinnacle by enough.</p>
      ) : (
        <>
          <div className="num flex flex-wrap gap-x-6 gap-y-1 text-sm">
            <span>{d.saved} saved{d.since && ` since ${kickoff(d.since)}`}</span>
            <span>CLV {d.avg_clv === null ? "—" : signedPct(d.avg_clv, 2)} <span className="text-muted">({d.with_clv} with a close, {pct(d.beat_close, 0)} beat it)</span></span>
            <span>{d.won} won of {d.settled} settled</span>
            <span>Profit at 1 unit: <span className={d.profit >= 0 ? "text-pos" : "text-neg"}>{d.profit.toFixed(2)}</span></span>
          </div>
          {d.by_check.length > 0 && <ChecksTable d={d} />}
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-muted">
                <tr>{["Match", "Pick", "Odds", "Pinnacle", "Value", "CLV", "Result"].map((h) => <th key={h} className="px-2 py-1">{h}</th>)}</tr>
              </thead>
              <tbody>
                {d.picks.map((p) => (
                  <tr key={p.id} className="border-t border-line">
                    <td className="px-2 py-1.5"><Link href={`/events/${p.event_id}`} className="hover:text-ref">{p.match}</Link><div className="text-xs text-muted">{kickoff(p.kickoff)}</div></td>
                    <td className="whitespace-nowrap px-2 py-1.5">{selectionLabel(p.market, p.selection, p.line)}</td>
                    <td className="num px-2 py-1.5">{odds(p.price)}<div className="text-xs text-muted">{book(p.bookmaker)}</div></td>
                    <td className="num px-2 py-1.5 text-ref">{pct(p.sharp_chance)}</td>
                    <td className="num px-2 py-1.5 text-pos">{signedPct(p.value)}</td>
                    <td className={`num px-2 py-1.5 ${p.clv === null ? "text-muted" : p.clv >= 0 ? "text-pos" : "text-neg"}`} title={p.clv_note ?? undefined}>{p.clv === null ? (p.clv_note ? "none" : "after kickoff") : signedPct(p.clv)}</td>
                    <td className="px-2 py-1.5">{p.result ? <Badge tone={p.result === "won" ? "pos" : p.result === "lost" ? "neg" : "muted"}>{p.result}</Badge> : <span className="text-xs text-muted">open</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ))}
    </Card>
  );
}

const KIND: Record<string, string> = { window: "Scheduled (T-24h, T-2h15)", extra: "Extra (T-60m, near misses)", close: "Closing (T-20m)" };

/** P3.1's measure: new paper picks per credit, by kind of odds check (docs/extra-checks-rule.md). */
function ChecksTable({ d }: { d: PaperSummary }) {
  return (
    <div className="mt-3 overflow-x-auto">
      <div className="mb-1 text-xs text-muted">Odds checks{d.checks_since && ` since ${kickoff(d.checks_since)}`}: new paper picks per credit spent</div>
      <table className="text-sm">
        <thead className="text-left text-xs text-muted">
          <tr>{["Check", "Checks", "Credits", "New picks", "Per 10 credits"].map((h) => <th key={h} className="px-2 py-1">{h}</th>)}</tr>
        </thead>
        <tbody>
          {d.by_check.map((c) => (
            <tr key={c.kind} className="border-t border-line">
              <td className="px-2 py-1.5">{KIND[c.kind] ?? c.kind}</td>
              <td className="num px-2 py-1.5">{c.checks}</td>
              <td className="num px-2 py-1.5">{c.credits}</td>
              <td className="num px-2 py-1.5">{c.picks}</td>
              <td className="num px-2 py-1.5">{c.per_credit === null ? "—" : (c.per_credit * 10).toFixed(2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
