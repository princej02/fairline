"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useState } from "react";
import { LogBetModal, type LogBetDraft } from "@/components/LogBetModal";
import { AlertToggle, useAlertState, useSuggestionAlerts } from "@/components/SuggestionAlerts";
import { Badge, Card, ErrorBox, Loading } from "@/components/ui";
import { api, type LineCombo, type LineMatch, type Lines, type LineSuggestion, type TypedPrice } from "@/lib/api";
import { book, kickoff, money, odds, pct, selectionLabel, signedPct } from "@/lib/format";

/** Server time, kept moving between refreshes, so badges age while the page is open. */
function useServerNow(serverNow: string | undefined, fetchedAt: number) {
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setTick(Date.now()), 5000);
    return () => clearInterval(t);
  }, []);
  // fetchedAt is 0 while a new query shows the previous data: count no time as passed then
  return serverNow ? Date.parse(serverNow) + (fetchedAt ? Math.max(0, tick - fetchedAt) : 0) : 0;
}

const ageMin = (iso: string, now: number) => Math.max(0, (now - Date.parse(iso)) / 60_000);
const ageText = (m: number) => (m < 1 ? "just now" : m < 60 ? `${Math.floor(m)} min ago` : m < 2880 ? `${Math.floor(m / 60)} h ago` : `${Math.floor(m / 1440)} days ago`);

function Age({ at, now, lab, updated }: { at: string | null; now: number; lab: Lines; updated?: string }) {
  if (!at) return <Badge>no odds yet</Badge>;
  const m = ageMin(at, now);
  const [tone, word] = m < lab.fresh_minutes ? (["pos", "fresh"] as const) : m < lab.stale_minutes ? (["warn", "ageing"] as const) : (["neg", "old"] as const);
  return (
    <span>
      <Badge tone={tone}>{word} · checked {ageText(m)}</Badge>
      {updated && <span className="block text-xs text-muted">book last changed it {ageText(ageMin(updated, now))}</span>}
    </span>
  );
}

const comboLabel = (c: Pick<LineCombo, "result" | "other">) =>
  `${{ home: "Home", draw: "Draw", away: "Away" }[c.result]} + ${{ over: "Over 2.5", under: "Under 2.5", yes: "both score", no: "not both score" }[c.other]}`;

type SetTyped = (t: TypedPrice) => void;
type LogCombo = (eventId: number, label: string, c: Pick<LineCombo, "family" | "result" | "other">, price: number, stake?: number, stakePct?: number | null) => void;
const typedKey = (t: Omit<TypedPrice, "price">) => `${t.event_id}:${t.family}:${t.result}:${t.other}`;

function ComboRow({ c, old, eventId, label, onTyped, onLog }: { c: LineCombo; old: boolean; eventId: number; label: string; onTyped: SetTyped; onLog: LogCombo }) {
  const [typed, setTyped] = useState("");
  const price = Number(typed);
  const valid = price > 1;
  const enough = valid && price >= c.min_price;
  const doubts = [c.experimental && "untested", old && "our odds are old"].filter(Boolean).join(", ");
  return (
    <tr className="border-t border-line">
      <td className="px-2 py-1.5">{comboLabel(c)} {c.experimental && <Badge tone="warn">experimental</Badge>}</td>
      <td className="num px-2 py-1.5">{pct(c.p)}</td>
      <td className="num px-2 py-1.5 text-muted">{pct(c.p_independent)}</td>
      <td className="num px-2 py-1.5">{odds(c.break_even)}</td>
      <td className="num px-2 py-1.5 font-medium">{odds(c.min_price)}</td>
      <td className="px-2 py-1.5">
        <input value={typed} onChange={(e) => { setTyped(e.target.value); onTyped({ event_id: eventId, family: c.family, result: c.result, other: c.other, price: Number(e.target.value) }); }} inputMode="decimal" aria-label={`Bookmaker price for ${comboLabel(c)}`} placeholder="price" className="num w-20 rounded border border-line bg-panel-2 px-2 py-1" />
      </td>
      <td className="whitespace-nowrap px-2 py-1.5 text-xs">
        {!valid ? null : enough ? <span className={doubts ? "text-warn" : "text-pos"}>above minimum ({signedPct(c.p * price - 1)}){doubts && `, but ${doubts}`}</span> : price >= c.break_even ? <span className="text-warn">above break-even, below minimum</span> : <span className="text-neg">below break-even</span>}
      </td>
      <td className="px-2 py-1.5">{valid && <button onClick={() => onLog(eventId, label, c, price)} className="rounded border border-line px-2 py-1 text-xs hover:bg-panel-2" title="Log a Bet Builder you placed at this price">Log bet</button>}</td>
    </tr>
  );
}

function MatchCombos({ m, now, lab, onTyped, onLog }: { m: LineMatch; now: number; lab: Lines; onTyped: SetTyped; onLog: LogCombo }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border-t border-line py-2">
      <button onClick={() => setOpen(!open)} aria-expanded={open} className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 text-left text-sm">
        <span className="text-muted">{open ? "▾" : "▸"}</span>
        <span className="font-medium">{m.label}</span>
        <span className="text-xs text-muted">{m.competition} · {kickoff(m.starts_at)}</span>
        <Age at={m.polled_at} now={now} lab={lab} />
      </button>
      {m.no_combos ? open && <p className="mt-2 text-sm text-muted">No combo odds: {m.no_combos}.</p> : (
        <div hidden={!open} className="mt-2 overflow-x-auto">
          <p className="mb-2 text-xs text-muted">
            From Pinnacle&apos;s match odds and {m.source_line} goals line (largest miss {pct(m.max_gap, 2)}).
            {m.source_line !== 2.5 && " Not tested on this goals line, so all are experimental."}
          </p>
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted">
              <tr>{["Combo", "Chance", "If unrelated", "Break-even", "Minimum", "Bookmaker price", "", ""].map((h, i) => <th key={i} className="px-2 py-1">{h}</th>)}</tr>
            </thead>
            <tbody>{m.combos.map((c) => <ComboRow key={`${c.family}${c.result}${c.other}`} c={c} eventId={m.event_id} label={m.label} onTyped={onTyped} onLog={onLog} old={!m.polled_at || ageMin(m.polled_at, now) >= lab.stale_minutes} />)}</tbody>
          </table>
        </div>
      )}
    </div>
  );
}

const draftFor = (s: LineSuggestion): LogBetDraft => ({
  event_id: s.event_id, label: s.label, market: s.market, line: s.line, selection: s.selection, bookmaker: s.bookmaker,
  price: s.price, stake: s.stake_amount, placed_at: new Date().toISOString(), p_model: null, strategy: "reference",
  suggested_stake_pct: s.stake_pct,
});

export default function LinesPage() {
  const [typed, setTyped] = useState<Record<string, TypedPrice>>({});
  const [sent, setSent] = useState<TypedPrice[]>([]);
  useEffect(() => {
    const t = setTimeout(() => setSent(Object.values(typed).filter((x) => x.price > 1 && x.price <= 1000)), 400);
    return () => clearTimeout(t);
  }, [typed]);
  const onTyped: SetTyped = (t) => setTyped((all) => ({ ...all, [typedKey(t)]: t }));
  const alerts = useAlertState();
  const q = useQuery({
    queryKey: ["lines", sent], queryFn: () => api.lines(sent), refetchInterval: 60_000, placeholderData: keepPreviousData,
    refetchIntervalInBackground: alerts === "on", // keep checking from a background tab so alerts still arrive
  });
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const [draft, setDraft] = useState<LogBetDraft | null>(null);
  const logCombo: LogCombo = (eventId, label, c, price, stake = 0, stakePct = null) =>
    setDraft({
      event_id: eventId, label, market: "1X2", line: null, selection: c.result,
      bookmaker: settings.data?.bettable_books.find((b) => !b.startsWith("betfair")) ?? "", price, stake,
      placed_at: new Date().toISOString(), p_model: null, strategy: "combo", suggested_stake_pct: stakePct,
      combo: { family: c.family, result: c.result, other: c.other, label: comboLabel(c) },
    });
  const now = useServerNow(q.data?.now, q.dataUpdatedAt);
  const lab = q.data;
  const cur = settings.data?.currency ?? "GBP";
  // a price that turned old or kicked off since the last refresh is dropped at once
  const live = lab?.suggestions.filter((s) => ageMin(s.polled_at, now) < lab.stale_minutes && Date.parse(s.starts_at) > now) ?? [];
  useSuggestionAlerts(lab && live, now, lab?.fresh_minutes ?? 0);

  // a combo is dropped at once if its typed price is edited
  const combos = lab?.combo_picks.filter((c) => ageMin(c.polled_at, now) < lab.stale_minutes && Date.parse(c.starts_at) > now && typed[typedKey(c)]?.price === c.price) ?? [];

  return (
    <div className="space-y-5">
      <div className="max-w-3xl">
        <h1 className="text-xl font-semibold">Line Lab</h1>
        <p className="text-sm text-muted">
          Bookmaker prices that beat the sharp price in the same odds check, and what combos are worth.
          A suggestion is not a guarantee: always check the price is still there.
        </p>
        <div className="mt-2"><AlertToggle /></div>
      </div>
      {q.isLoading ? <Loading /> : q.isError && !lab ? <ErrorBox error={q.error} /> : lab && (
        <>
          {q.isError && <ErrorBox error={q.error} />}
          <Card title="Suggested lines">
            {live.length === 0 && combos.length === 0 ? (

              <p className="text-sm text-muted">
                Nothing to suggest. Prices must be under {lab.stale_minutes} minutes old and beat the sharp price by at least {pct(lab.min_ev, 0)}.
              </p>
            ) : live.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-left text-xs text-muted">
                    <tr>{["Match", "Bet", "Book", "Odds", "Sharp chance", "Value", "Stake", "Price age", ""].map((h, i) => <th key={i} className="px-2 py-1.5">{h}</th>)}</tr>
                  </thead>
                  <tbody>
                    {live.map((s) => (
                      <tr key={s.event_id} className="border-t border-line align-top">
                        <td className="px-2 py-2"><Link href={`/events/${s.event_id}`} className="hover:text-ref">{s.label}</Link><div className="text-xs text-muted">{s.competition} · {kickoff(s.starts_at)}</div></td>
                        <td className="whitespace-nowrap px-2 py-2">{selectionLabel(s.market, s.selection, s.line)}</td>
                        <td className="whitespace-nowrap px-2 py-2">{book(s.bookmaker)}</td>
                        <td className="num px-2 py-2">{odds(s.price)}{s.effective_price !== s.price && <div className="text-xs text-muted">{odds(s.effective_price)} net</div>}</td>
                        <td className="num px-2 py-2 text-ref">{pct(s.p_ref)}<div className="text-xs text-muted">{book(s.ref_book)}</div></td>
                        <td className="num px-2 py-2 text-pos">{signedPct(s.ev)}</td>
                        <td className="num px-2 py-2">{s.stake_amount > 0 ? <>{money(s.stake_amount, cur)}<div className="text-xs text-muted">{pct(s.stake_pct, 2)}</div></> : <span className="text-xs text-muted">{s.capped_by.length ? "no room left" : `under ${money(lab.stake_round_to, cur)}`}</span>}</td>
                        <td className="px-2 py-2"><Age at={s.polled_at} now={now} lab={lab} updated={s.book_updated_at} /></td>
                        <td className="px-2 py-2"><button disabled={!settings.data || s.stake_amount <= 0} onClick={() => setDraft(draftFor(s))} className="disabled:opacity-40 rounded border border-line px-2 py-1 text-xs hover:bg-panel-2">Log bet</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {combos.length > 0 && (
              <ul className="mt-3 space-y-2 text-sm">
                {combos.map((c) => (
                  <li key={typedKey(c)} className="rounded border border-line p-3">
                    <span className="font-medium">{c.label}: {comboLabel(c)}</span> at <span className="num">{odds(c.price)}</span>, stake{" "}
                    <b className="num">{c.stake_amount > 0 ? money(c.stake_amount, cur) : c.capped_by.length ? "none, no room left" : `none, under ${money(lab.stake_round_to, cur)}`}</b>
                    {c.instead_of_single && " "}
                    {c.instead_of_single && <Badge tone="warn">instead of the single</Badge>}{" "}
                    <button disabled={!settings.data} onClick={() => logCombo(c.event_id, c.label, c, c.price, c.stake_amount, c.stake_pct)} className="ml-2 rounded border border-line px-2 py-0.5 text-xs hover:bg-panel-2 disabled:opacity-40">Log bet</button>
                    <div className="text-xs text-muted">
                      Sized on a cautious {pct(c.p_cautious)} chance (our estimate is {pct(c.p)}). From the price you typed. Choosing a combo over a single
                      could not be tested on past odds. Logged combos are tracked on their own, with an estimated CLV. Do not take both.
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {(live.length > 0 || combos.length > 0) && (
              <p className="mt-3 text-xs text-muted">Stakes are rounded down to {money(lab.stake_round_to, cur)} and allow for your open bets, including any on the same match.</p>
            )}
            <div className="mt-4 text-xs text-muted">
              Next planned odds checks:{" "}
              {lab.next_polls.length ? lab.next_polls.map((n) => `${n.competition} ${kickoff(n.at)}`).join(" · ") : "none in the next few days"}.
              {" "}A check can be skipped to stay within the monthly credit budget.
            </div>
          </Card>

          <Card title="Combo odds">
            <p className="text-sm text-muted">
              Only consider a Bet Builder at or above <b>Minimum</b> (break-even plus {pct(lab.combo_margin, 0)}). Type in your bookmaker&apos;s price to compare.
              Check the price age: old prices make these chances old too.
            </p>
            <div className="mt-3">
              {lab.matches.length === 0 ? <p className="text-sm text-muted">No matches coming up.</p> : lab.matches.map((m) => <MatchCombos key={m.event_id} m={m} now={now} lab={lab} onTyped={onTyped} onLog={logCombo} />)}
            </div>
          </Card>
        </>
      )}
      {draft && settings.data && <LogBetModal draft={draft} books={settings.data.bettable_books} currency={cur} onClose={() => setDraft(null)} />}
    </div>
  );
}
