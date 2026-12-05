"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type AssistantFile } from "@/lib/api";
import { kickoff } from "@/lib/format";
import { ErrorBox } from "./ui";

const ACCEPT = ".md,.markdown,.txt,text/markdown,text/plain";

/** One file's text, fetched when opened. */
function FileText({ id }: { id: number }) {
  const q = useQuery({ queryKey: ["research-file", id], queryFn: () => api.researchFile(id) });
  if (q.isLoading) return <p className="text-xs text-muted">Loading…</p>;
  if (q.isError) return <ErrorBox error={q.error} />;
  return <pre className="mt-1 max-h-80 overflow-auto whitespace-pre-wrap rounded border border-line bg-panel-2 p-2 text-xs">{q.data?.body}</pre>;
}

function FileRow({ f }: { f: AssistantFile }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const remove = useMutation({ mutationFn: () => api.removeResearchFile(f.id), onSuccess: () => qc.invalidateQueries({ queryKey: ["assistant"] }) });
  const confirmRemove = () => {
    if (window.confirm(`Delete ${f.name}? This can't be undone. Runs that already read it keep what they were sent.`)) remove.mutate();
  };
  return (
    <li className="py-1.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <button onClick={() => setOpen(!open)} aria-expanded={open} className="font-medium hover:text-ref">{open ? "▾" : "▸"} {f.name}</button>
        <span className="text-xs text-muted">
          {f.chars.toLocaleString()} characters · uploaded {kickoff(f.uploaded_at)}
        </span>
        <button onClick={confirmRemove} disabled={remove.isPending} className="text-xs text-muted hover:text-neg disabled:opacity-40">delete</button>
      </div>
      {remove.isError && <ErrorBox error={remove.error} />}
      {open && <FileText id={f.id} />}
    </li>
  );
}

/** Upload .md / .txt research for one gameweek (button or drag and drop), and the files already there. */
export function GameweekFiles({ competition, gameweek, files, maxChars }: { competition: string; gameweek: string; files: AssistantFile[]; maxChars: number }) {
  const qc = useQueryClient();
  const [over, setOver] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const used = files.reduce((n, f) => n + f.chars, 0);
  const upload = useMutation({
    mutationFn: async (list: File[]) => {
      const failed: string[] = [];
      for (const file of list) {
        try {
          await api.addResearchFile(competition, gameweek, file.name, await file.text());
        } catch (e) {
          failed.push(`${file.name}: ${(e as Error).message}`);
        }
      }
      return failed;
    },
    onSuccess: (failed) => {
      setErrors(failed);
      qc.invalidateQueries({ queryKey: ["assistant"] });
    },
  });
  const take = (list: FileList | null) => list && list.length > 0 && upload.mutate(Array.from(list));
  const id = `files-${competition}-${gameweek}`;
  return (
    <div
      className={`mt-3 rounded border border-dashed p-3 ${over ? "border-ref bg-panel-2" : "border-line"}`}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); take(e.dataTransfer.files); }}
    >
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <label htmlFor={id} className="cursor-pointer rounded border border-line px-3 py-1 hover:bg-panel-2">{upload.isPending ? "Uploading…" : "Add research files"}</label>
        <input id={id} type="file" accept={ACCEPT} multiple className="hidden" onChange={(e) => { take(e.target.files); e.target.value = ""; }} />
        <span className="text-xs text-muted">
          or drop .md / .txt files here. Sent to the AI after your notes, each under its name. {used.toLocaleString()} / {maxChars.toLocaleString()} characters.
        </span>
      </div>
      {errors.length > 0 && <ul className="mt-2 text-xs text-neg">{errors.map((e) => <li key={e}>{e}</li>)}</ul>}
      {files.length > 0 && <ul className="mt-2 divide-y divide-line">{files.map((f) => <FileRow key={f.id} f={f} />)}</ul>}
    </div>
  );
}

/** Every upload, newest first, grouped by league and gameweek. */
export function FileHistory({ files }: { files: AssistantFile[] }) {
  const [open, setOpen] = useState(false);
  if (files.length === 0) return null;
  const groups = new Map<string, AssistantFile[]>();
  for (const f of files) {
    const k = `${f.competition} · ${f.gameweek.split(":")[1]}`;
    groups.set(k, [...(groups.get(k) ?? []), f]);
  }
  return (
    <div>
      <button onClick={() => setOpen(!open)} aria-expanded={open} className="text-sm hover:text-ref">{open ? "▾" : "▸"} {files.length} file{files.length > 1 ? "s" : ""} uploaded</button>
      {open && (
        <div className="mt-2 space-y-3">
          {[...groups].map(([k, fs]) => (
            <div key={k}>
              <div className="text-xs text-muted">{k}</div>
              <ul className="divide-y divide-line">{fs.map((f) => <FileRow key={f.id} f={f} />)}</ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
