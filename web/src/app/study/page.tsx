"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Card, ErrorBox, Loading } from "@/components/ui";
import { api } from "@/lib/api";

const usd = (x: number) => `$${x.toFixed(2)}`;
const EXAMPLES = ["How are my bets doing against the closing price?", "Are any odds too old to trust?", "Why is there nothing to suggest?"];

export default function StudyPage() {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["study"], queryFn: api.study });
  const [question, setQuestion] = useState("");
  const ask = useMutation({
    mutationFn: (q: string) => api.askStudy(q),
    onSettled: () => qc.invalidateQueries({ queryKey: ["study"] }),
  });
  const s = status.data;
  const ready = Boolean(s?.available) && !ask.isPending && question.trim().length >= 3;

  return (
    <div className="max-w-3xl space-y-5">
      <div>
        <h1 className="text-xl font-semibold">Study helper</h1>
        <p className="text-sm text-muted">
          Explains your own data. It cannot make up chances, choose or rank bets, suggest stakes, or change anything.
        </p>
      </div>
      {status.isLoading ? <Loading /> : status.isError ? <ErrorBox error={status.error} /> : s && (
        <>
          <Card title="Status">
            <p className="text-sm">
              <Badge tone={s.available ? "pos" : "muted"}>{s.available ? "on" : "off"}</Badge>{" "}
              {s.reason ?? `Ready, using ${s.model}.`}
            </p>
            <p className="num mt-2 text-sm text-muted">Spent this month: {usd(s.spent_usd)} of {usd(s.cap_usd)}</p>
            <p className="mt-2 text-xs text-muted">
              When you ask, your question and the data it looks up go to Anthropic, which bills you. That data can be your latest 50 bets
              (with stakes and results), your totals, and the current odds and combo odds. Bet notes are never sent. Fairline keeps
              only the cost, not the question or answer.
            </p>
          </Card>
          <Card title="Ask">
            <form onSubmit={(e) => { e.preventDefault(); if (ready) ask.mutate(question.trim()); }} className="space-y-3">
              <textarea value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={1000} rows={3} disabled={!s.available} aria-label="Your question" placeholder="Ask about your bets or the odds" className="w-full rounded border border-line bg-panel-2 px-3 py-2 text-sm disabled:opacity-50" />
              <div className="flex flex-wrap gap-2">
                {EXAMPLES.map((x) => (
                  <button key={x} type="button" disabled={!s.available} onClick={() => setQuestion(x)} className="rounded border border-line px-2 py-1 text-xs text-muted hover:bg-panel-2 disabled:opacity-50">{x}</button>
                ))}
              </div>
              <button disabled={!ready} className="rounded border border-line px-3 py-1.5 text-sm hover:bg-panel-2 disabled:opacity-40">{ask.isPending ? "Asking…" : "Ask"}</button>
            </form>
          </Card>
          {ask.isError && <ErrorBox error={ask.error} />}
          {ask.data && !ask.isPending && (
            <Card title="Answer">
              {ask.data.answer ? <p className="whitespace-pre-wrap text-sm">{ask.data.answer}</p> : <p className="text-sm text-warn">{ask.data.problem}</p>}
              <p className="mt-3 text-xs text-muted">
                Cost {usd(ask.data.cost_usd)}.
                {ask.data.answer && " Every number was found in the data below, but it can still be used in the wrong way. Check it."}
              </p>
              {ask.data.sources.map((x) => (
                <details key={x.ref} className="mt-2 text-sm">
                  <summary className="cursor-pointer">[{x.ref}] {x.title}</summary>
                  <pre className="mt-2 max-h-80 overflow-auto rounded border border-line bg-panel-2 p-3 text-xs">{JSON.stringify(x.data, null, 2)}</pre>
                </details>
              ))}
            </Card>
          )}
        </>
      )}
    </div>
  );
}
