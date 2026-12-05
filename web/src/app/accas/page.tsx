"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useState } from "react";
import { LogBetModal, type LogBetDraft } from "@/components/LogBetModal";
import { FileHistory, GameweekFiles } from "@/components/ResearchFiles";
import { Badge, Card, ErrorBox, Loading } from "@/components/ui";
import { api, type AssistantGameweek, type AssistantPick, type AssistantRun } from "@/lib/api";
import { book, kickoff, money, odds, pct, selectionLabel, signedPct } from "@/lib/format";

const usd = (x: number) => `$${x.toFixed(2)}`;
const OLD_MINUTES = 30;
const isOld = (iso: string, now: number) => now > 0 && now - Date.parse(iso) > OLD_MINUTES * 60_000;

/** The time, updated every 30 seconds after the page loads; 0 before that. */
function useNow() {
  const [now, setNow] = useState(0);
  useEffect(() => {
    const tick = () => setNow(Date.now());
    const first = setTimeout(tick, 0);
    const t = setInterval(tick, 30_000);
    return () => { clearTimeout(first); clearInterval(t); };
  }, []);
  return now;
}
const ret = (chance: number, price: number | null) => (price === null ? null : chance * price - 1);

function draftFor(p: AssistantPick): LogBetDraft {
  const legs = p.legs.map((l) => ({
    event_id: l.event_id, label: l.match, market: l.market, line: l.line, selection: l.selection,
    price: (p.bookmaker ? l.prices[p.bookmaker] : l.best_price) ?? 0, // 0: you type the price you got
  }));
  const first = p.legs[0];
  return {
    event_id: first.event_id, label: first.match, market: first.market, line: first.line, selection: first.selection,
    bookmaker: p.bookmaker ?? first.best_book ?? "", price: p.price ?? 0, stake: 0, placed_at: new Date().toISOString(),
    p_model: null, strategy: `ai_${p.kind}_acca`, suggested_stake_pct: null, legs,
  };
}

const LEG_ROW: Record<string, string> = { won: "bg-pos/10", lost: "bg-neg/15", void: "opacity-60", open: "" };

function Acca({ p, now, onLog, meta }: { p: AssistantPick; now: number; onLog: (d: LogBetDraft) => void; meta?: React.ReactNode }) {
  const old = p.legs.some((l) => isOld(l.odds_checked, now));
  const won = p.legs.filter((l) => l.result === "won").length;
  const decided = p.legs.filter((l) => l.result).length;
  const unpriced = p.legs.filter((l) => l.best_price === null).length;
  const fair = 1 / p.sharp_chance;
  const started = now > 0 && p.legs.some((l) => Date.parse(l.kickoff) <= now);
  return (
    <div className="rounded-lg border border-line p-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="font-medium">{p.kind === "big" ? "Big acca" : "Short acca"} · {p.legs.length} legs</h3>
        {p.kind === "short" && <Badge tone="muted">most likely to win, not guaranteed</Badge>}
        {p.result && <Badge tone={p.result === "won" ? "pos" : p.result === "lost" ? "neg" : "muted"}>{p.result}</Badge>}
        {!p.result && decided > 0 && <span className="num text-xs text-pos">{won} of {p.legs.length} legs won so far</span>}
      </div>
      {meta && <p className="mt-0.5 text-xs text-muted">{meta}</p>}
      <p className="mt-1 text-sm text-muted">{p.summary}</p>
      <div className="mt-3 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
        <div>
          <div className="text-xs text-muted">Odds</div>
          {unpriced > 0 ? (
            <>
              <div className="num text-lg font-semibold">fair {odds(fair)}</div>
              <div className="text-xs text-muted">{unpriced} leg{unpriced > 1 ? "s" : ""} to price at your bookmaker. Worth it only above {odds(fair)}.</div>
            </>
          ) : (
            <>
              <div className="num text-lg font-semibold">{odds(p.price)}</div>
              <div className="text-xs text-muted">{p.bookmaker ? book(p.bookmaker) : "no one bookmaker has every leg"}</div>
            </>
          )}
        </div>
        <div><div className="text-xs text-muted">AI chance</div><div className="num text-lg">{pct(p.ai_chance)}</div><div className={`num text-xs ${(ret(p.ai_chance, p.price) ?? 0) >= 0 ? "text-pos" : "text-neg"}`}>{signedPct(ret(p.ai_chance, p.price))} return</div></div>
        <div><div className="text-xs text-muted">Pinnacle chance</div><div className="num text-lg text-ref">{pct(p.sharp_chance)}</div><div className={`num text-xs ${(ret(p.sharp_chance, p.price) ?? 0) >= 0 ? "text-pos" : "text-neg"}`}>{signedPct(ret(p.sharp_chance, p.price))} return</div></div>
        <div className="flex items-end justify-end">
          <button disabled={started} onClick={() => onLog(draftFor(p))} className="rounded border border-line px-3 py-1.5 text-sm hover:bg-panel-2 disabled:opacity-40">{started ? "Started" : "Log this acca"}</button>
        </div>
      </div>
      {old && !p.result && <p className="mt-2 text-xs text-warn">Some odds are over {OLD_MINUTES} minutes old. Check the prices before betting.</p>}
      <div className="mt-3 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted">
            <tr>{["Match", "Pick", "Odds", "Pinnacle", "AI", "Why"].map((h) => <th key={h} className="px-2 py-1">{h}</th>)}</tr>
          </thead>
          <tbody>
            {p.legs.map((l) => (
              <tr key={l.event_id} className={`border-t border-line align-top ${LEG_ROW[l.result ?? "open"]}`}>
                <td className="px-2 py-1.5">
                  <Link href={`/events/${l.event_id}`} className="hover:text-ref">{l.match}</Link>{" "}
                  {l.result && <Badge tone={l.result === "won" ? "pos" : l.result === "lost" ? "neg" : "muted"}>{l.result === "lost" ? "lost the acca" : l.result}</Badge>}
                  <div className="text-xs text-muted">{kickoff(l.kickoff)}</div>
                </td>
                <td className="whitespace-nowrap px-2 py-1.5">{selectionLabel(l.market, l.selection, l.line)}</td>
                <td className="num px-2 py-1.5">
                  {l.best_price === null ? <span title="We have no bookmaker price for this market: check yours"><span className="text-muted">check</span><div className="text-xs text-muted">fair {odds(l.fair_odds)}</div></span> : odds(p.bookmaker ? l.prices[p.bookmaker] : l.best_price)}
                </td>
                <td className="num px-2 py-1.5 text-ref">{pct(l.sharp_chance)}{l.chance_source === "score_grid" && <div className="text-xs text-muted" title="From a score grid fitted to Pinnacle's prices, not a quoted market">estimate</div>}</td>
                <td className="num whitespace-nowrap px-2 py-1.5">{pct(l.ai_chance)} {l.flagged && <Badge tone="warn" title="The AI rates this well above Pinnacle">much higher</Badge>}</td>
                <td className="min-w-[16rem] px-2 py-1.5 text-xs text-muted">{l.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const TRIGGER: Record<AssistantRun["trigger"], string> = { schedule: "Automatic run", manual: "Run by you", replacement: "New one after a loss" };
const runMeta = (r: AssistantRun) =>
  `${TRIGGER[r.trigger]} at ${kickoff(r.ran_at)} · cost ${usd(r.cost_usd)}${r.files_used.length > 0 ? ` · read ${r.files_used.join(", ")}` : ""}`;

/** The latest acca of each kind that has not lost; lost and older ones go under "earlier". */
function Suggestions({ g, now, onLog }: { g: AssistantGameweek; now: number; onLog: (d: LogBetDraft) => void }) {
  const [older, setOlder] = useState(false);
  const all = g.runs.flatMap((r) => r.picks.map((p) => ({ p, r }))); // newest run first
  const latest = (["big", "short"] as const).map((k) => all.find((x) => x.p.kind === k)).filter((x) => x !== undefined);
  const current = latest.filter((x) => x.p.result !== "lost");
  const lostNow = latest.filter((x) => x.p.result === "lost");
  const earlier = all.filter((x) => !current.includes(x));
  const problem = g.runs[0]?.status === "failed" ? g.runs[0].problem : null;
  return (
    <div className="space-y-3">
      {g.runs[0]?.status === "running" && <p className="text-sm text-muted">Still running…</p>}
      {problem && <p className="text-sm text-warn">Latest run gave no suggestions: {problem}</p>}
      {lostNow.map(({ p }) => (
        <p key={p.kind} className="text-sm text-muted">
          The {p.kind} acca lost (shown under earlier accas). A new one is suggested within a few minutes from the matches not started yet,
          when enough are left ({p.kind === "big" ? "6 or more" : "2 or more"}).
        </p>
      ))}
      {current.length === 0 && lostNow.length === 0 && !problem && <p className="text-sm text-muted">No suggestions yet.</p>}
      {current.map(({ p, r }) => <Acca key={`${r.id}${p.kind}`} p={p} now={now} onLog={onLog} meta={runMeta(r)} />)}
      {earlier.length > 0 && (
        <div>
          <button onClick={() => setOlder(!older)} className="text-xs text-muted hover:text-text">{older ? "▾" : "▸"} {earlier.length} earlier acca{earlier.length > 1 ? "s" : ""} ({earlier.filter((x) => x.p.result === "lost").length} lost)</button>
          {older && <div className="mt-2 space-y-4">{earlier.map(({ p, r }) => <Acca key={`${r.id}${p.kind}`} p={p} now={now} onLog={onLog} meta={runMeta(r)} />)}</div>}
        </div>
      )}
    </div>
  );
}

function GameweekCard({ g, now, canRun, filesMaxChars, onLog }: { g: AssistantGameweek; now: number; canRun: boolean; filesMaxChars: number; onLog: (d: LogBetDraft) => void }) {
  const qc = useQueryClient();
  const [showNotes, setShowNotes] = useState(false);
  const clearNotes = useMutation({ mutationFn: () => api.saveNotes(g.competition, g.gameweek, ""), onSuccess: () => qc.invalidateQueries({ queryKey: ["assistant"] }) });
  const run = useMutation({ mutationFn: () => api.runAssistant(g.competition, g.gameweek), onSuccess: (page) => qc.setQueryData(["assistant"], page) });
  const started = now > 0 && Date.parse(g.first_kickoff) <= now;
  return (
    <Card title={`${g.competition} · ${g.round ? `round ${g.round}` : g.gameweek.split(":")[1]}`}>
      <p className="text-sm text-muted">
        {g.matches} matches · first kickoff {kickoff(g.first_kickoff)} ·{" "}
        {started ? "under way" : `the AI runs by itself at ${kickoff(g.run_at)}`}
      </p>
      <div className="mt-3">
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={() => run.mutate()} disabled={!canRun || run.isPending} className="rounded border border-line px-3 py-1 text-sm hover:bg-panel-2 disabled:opacity-40">{run.isPending ? "Running… (up to a minute or two)" : "Run now"}</button>
          <span className="text-xs text-muted">Uses the research files below and the latest odds.</span>
        </div>
        {g.notes && (
          <div className="mt-2 text-xs text-muted">
            <button onClick={() => setShowNotes(!showNotes)} className="hover:text-text">{showNotes ? "▾" : "▸"} Notes typed earlier ({g.notes.length.toLocaleString()} characters), still sent with the files</button>{" "}
            <button onClick={() => window.confirm("Delete the notes typed earlier for this gameweek? This can't be undone.") && clearNotes.mutate()} className="hover:text-neg">delete</button>
            {showNotes && <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap rounded border border-line bg-panel-2 p-2">{g.notes}</pre>}
            {clearNotes.isError && <ErrorBox error={clearNotes.error} />}
          </div>
        )}
        {g.close_matches.length > 0 && (
          <div className="mt-3 rounded border border-line p-3 text-sm">
            <div className="text-xs text-muted">Close matches: the draw is likely enough to consider it, or a double chance. Pinnacle&apos;s chances:</div>
            <ul className="mt-1 space-y-0.5">
              {g.close_matches.map((m) => (
                <li key={m.event_id} className="num">
                  <Link href={`/events/${m.event_id}`} className="hover:text-ref">{m.match}</Link>{" "}
                  <span className="text-muted">{kickoff(m.kickoff)} · home {pct(m.home)} · </span><b>draw {pct(m.draw)}</b><span className="text-muted"> · away {pct(m.away)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        <GameweekFiles competition={g.competition} gameweek={g.gameweek} files={g.files} maxChars={filesMaxChars} />
        {run.isError && <div className="mt-2"><ErrorBox error={run.error} /></div>}
      </div>
      <div className="mt-4"><Suggestions g={g} now={now} onLog={onLog} /></div>
      <div className="mt-4 border-t border-line pt-3">
        <h3 className="text-xs font-medium uppercase tracking-wider text-muted">Single value bets (Line Lab, no AI)</h3>
        {g.singles.length === 0 ? (
          <p className="mt-1 text-sm text-muted">None right now: no fresh price beats Pinnacle by enough.</p>
        ) : (
          <ul className="mt-1 space-y-1 text-sm">
            {g.singles.map((s) => (
              <li key={`${s.event_id}${s.market}${s.selection}`}>
                {s.match}: {selectionLabel(s.market, s.selection, s.line)} at <span className="num">{odds(s.price)}</span> ({book(s.bookmaker)}),
                Pinnacle {pct(s.sharp_chance)}, value <span className="text-pos">{signedPct(s.value)}</span>, stake {money(s.stake_amount)}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}

export default function AccasPage() {
  const q = useQuery({ queryKey: ["assistant"], queryFn: api.assistant, refetchInterval: 60_000 });
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const [draft, setDraft] = useState<LogBetDraft | null>(null);
  const now = useNow();
  const d = q.data;
  return (
    <div className="max-w-5xl space-y-5">
      <div>
        <h1 className="text-xl font-semibold">AI accas</h1>
        <p className="text-sm text-muted">
          Two hours before each gameweek, the AI suggests a big acca and a short one from your research files and the latest odds. Legs turn green or red as matches finish, and an acca that loses is replaced by a new one from the matches not started yet. The chances in
          the AI column are its own judgement; Pinnacle&apos;s are shown beside them. You choose the stake.
        </p>
      </div>
      {q.isLoading ? <Loading /> : q.isError && !d ? <ErrorBox error={q.error} /> : d && (
        <>
          <Card title="Status">
            <p className="text-sm">
              <Badge tone={d.status.available ? "pos" : "muted"}>{d.status.available ? "on" : "off"}</Badge>{" "}
              {d.status.reason ?? `Ready, using ${d.status.model}.`}
            </p>
            <p className="num mt-1 text-sm text-muted">Spent this month: {usd(d.status.spent_usd)} of {usd(d.status.cap_usd)}</p>
            <p className="mt-2 text-xs text-muted">
              Each run sends your notes and research files for that gameweek, its odds and each team&apos;s recent results to Anthropic, which bills you.
              Legs can be match result and over/under 2.5 (with bookmaker prices), or double chance, draw no bet, both teams to
              score and over/under 1.5 or 3.5, which you price at your bookmaker (fair odds are shown). Goals markets other than 2.5
              are estimates from a score grid. Player markets are left out: there is no data to give them an honest chance.
            </p>
          </Card>
          {d.files.length > 0 && (
            <Card title="Research files">
              <FileHistory files={d.files} />
              <p className="mt-2 text-xs text-muted">Every file you have uploaded, by league and gameweek. Each run lists the files it read.</p>
            </Card>
          )}
          {d.record.length > 0 && (
            <Card title="Record so far">
              <ul className="space-y-1 text-sm">
                {d.record.map((r) => (
                  <li key={r.kind} className="num">
                    {r.kind === "big" ? "Big accas" : "Short accas"}: {r.won} won of {r.settled}. The AI expected {(r.ai_expected * r.settled).toFixed(1)} wins,
                    Pinnacle {(r.sharp_expected * r.settled).toFixed(1)}. Profit at 1 unit each: <span className={r.profit >= 0 ? "text-pos" : "text-neg"}>{r.profit.toFixed(2)}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-xs text-muted">Counts every suggestion, whether or not you bet it. A few results say little.</p>
            </Card>
          )}
          {d.gameweeks.length === 0 ? <p className="text-sm text-muted">No gameweeks in the next few days.</p> : d.gameweeks.map((g) => (
            <GameweekCard key={`${g.competition}${g.gameweek}`} g={g} now={now} canRun={d.status.available} filesMaxChars={d.files_max_chars} onLog={setDraft} />
          ))}
        </>
      )}
      {draft && settings.data && <LogBetModal draft={draft} books={settings.data.bettable_books} currency={settings.data.currency} onClose={() => setDraft(null)} />}
    </div>
  );
}
