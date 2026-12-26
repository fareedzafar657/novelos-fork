"use client";

import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { PanelReview } from "@/components/research/panel-review";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { sources, type Purpose, type Receipt, type Result } from "@/lib/api/sources";

type Progress = { state: string; message?: string };
const message = (e: unknown) => e instanceof Error ? e.message : "Try this item again.";

export function BatchReview({ root, rows, refresh }: {
  root: string; rows: Receipt[]; refresh: () => void;
}) {
  const items = rows.filter(r => r.storage === "reference" || r.rights.includes("extract"));
  const [selected, set] = useState<string[]>([]);
  const [progress, update] = useState<Record<string, Progress>>({});
  const [opened, show] = useState<{ id: string; result: Result }>();
  const [busy, start] = useState(false);
  const stop = useRef(false);
  useEffect(() => () => { stop.current = true; }, []);
  const current = items.find(r => r.id === opened?.id);
  if (!items.length) return null;
  const pending = items.filter(r => selected.includes(r.id) && progress[r.id]?.state !== "Complete" && !r.ready);
  const failed = items.filter(r => selected.includes(r.id) && progress[r.id]?.state === "Failed");
  async function run(batch: Receipt[]) {
    const sites = batch.filter(r => r.storage === "wiki" && !r.ready);
    if (sites.length && !confirm("Contact these sites and retain the approved revisions?\n" +
      sites.map(r => r.url).join("\n"))) return;
    stop.current = false;
    start(true);
    for (const row of batch) {
      if (stop.current) break;
      const mark = (state: string, message?: string) => update(p => ({ ...p, [row.id]: { state, message } }));
      mark("Reading");
      try {
        const result = await sources.extract(root, row);
        show({ id: row.id, result });
        set(ids => ids.filter(id => id !== row.id));
        mark("Complete", result.units.length + " units");
      } catch (e) {
        mark("Failed", message(e));
      }
    }
    start(false);
    refresh();
  }
  return <section className="mb-6 space-y-3 rounded-xl border border-rule bg-sheet p-5">
    <h2 className="font-display text-xl font-bold">Review sources</h2>
    <p className="text-sm text-body">Select up to 20 receipts. Citations stay local. Only managed copies and authorized wiki previews are saved. No claims are published.</p>
    <div className="max-h-72 divide-y divide-rule overflow-auto">
      {items.map(r => <div key={r.id} className="flex flex-wrap items-center gap-3 py-2 text-sm">
        <label className="min-w-0 flex-1 break-words">
          <input type="checkbox" checked={selected.includes(r.id)}
            disabled={busy || !!r.ready || (selected.length >= 20 && !selected.includes(r.id))}
            onChange={e => set(e.target.checked ? [...selected, r.id] : selected.filter(id => id !== r.id))} />
          {" "}{r.title} / {r.revision} / {r.locator}
        </label>
        <span role="status" className="max-w-full break-words">
          {progress[r.id]?.state ?? (r.ready ? "Saved" : "Pending")} {progress[r.id]?.message}
        </span>
        <Button size="sm" variant="secondary" disabled={busy} onClick={() => run([r])}>
          {r.ready ? "Open preview" : r.storage === "wiki" ? "Capture revision" : "Inspect"}
        </Button>
      </div>)}
    </div>
    <div className="flex flex-wrap gap-2">
      <Button disabled={busy || !pending.length} onClick={() => run(pending)}>Process selected ({pending.length})</Button>
      {!!failed.length && <Button variant="secondary" disabled={busy} onClick={() => run(failed)}>Retry failed ({failed.length})</Button>}
      {busy && <Button variant="ghost" onClick={() => { stop.current = true; }}>Stop after this item</Button>}
    </div>
    {current && opened && <Units root={root} key={current.id} row={current} result={opened.result} close={() => show(undefined)} />}
  </section>;
}

function Units({ root, row, result, close }: { root: string; row: Receipt; result: Result; close: () => void }) {
  const [index, select] = useState(0);
  const unit = result.units[index] ?? result.units[0];
  return <div className="space-y-3 border-t border-rule pt-4 text-sm">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <strong className="break-words">{row.title} / {row.edition} / {row.locator} / {result.format}</strong>
      <Button size="sm" variant="ghost" onClick={close}>Close preview</Button>
    </div>
    {result.warnings?.map((w, i) => <p key={i}>{w}</p>)}
    {unit.cells ? <div className="max-h-96 overflow-auto">
      <table className="text-left"><tbody>
        {result.units.map(r => <tr key={r.locator} className="border-b border-rule">
          <th scope="row" className="p-2">{r.locator}</th>
          {r.cells?.map(c => <td key={c.address} className="min-w-28 whitespace-pre-wrap break-words p-2">
            <span className="block text-xs text-muted">{c.address} {c.format}</span>{c.value}
          </td>)}
        </tr>)}
      </tbody></table>
    </div> : <>
      <div className="flex gap-2 overflow-x-auto pb-2">
        {result.units.map((u, i) => <button key={i} type="button" aria-pressed={i === index} onClick={() => select(i)}
          className="w-32 shrink-0 break-words rounded border border-rule p-2 aria-pressed:border-ink">
          {u.thumbnail && <Image src={"data:image/jpeg;base64," + u.thumbnail} unoptimized width={128} height={160}
            alt="" className="h-32 object-contain" />}{i + 1}. {u.locator}
        </button>)}
      </div>
      <strong>{unit.title || unit.locator}</strong>
      {unit.thumbnail && row.storage === "managed" ?
        <PanelReview key={index} root={root} row={row} page={index + 1} navigate={n => select(n - 1)} /> :
        unit.ocr && <p>Register a managed copy with extraction rights for saved visual review.</p>}
      <p className="max-h-80 overflow-auto whitespace-pre-wrap break-words">{unit.text}</p>
    </>}
  </div>;
}

type Prepared = Awaited<ReturnType<typeof sources.preview>>;
type Entry = { file: File; preview?: Prepared; error?: string; receipt?: string };

export function BulkFiles({ root, purpose, done }: { root: string; purpose: Purpose; done: () => void }) {
  const stop = useRef(false);
  useEffect(() => { stop.current = false; return () => { stop.current = true; }; }, []);
  const [open, toggle] = useState(false);
  const [entries, set] = useState<Entry[]>([]);
  const [busy, start] = useState(false);
  const [error, warn] = useState("");
  const [edition, edit] = useState("");
  const [revision, revise] = useState("");
  const [allowed, permit] = useState(false);
  if (!open) return <Button variant="secondary" onClick={() => toggle(true)}>Register multiple files</Button>;
  async function review(files: File[]) {
    if (files.length > 20 || files.some(f => f.size > 25 * 1024 * 1024 || !f.size)) {
      warn("Choose up to 20 nonempty files, each up to 25 MB."); return;
    }
    warn("");
    start(true);
    const next: Entry[] = [];
    for (const file of files) {
      if (stop.current) break;
      try {
        const preview = await sources.preview(root, {
          destination: purpose, title: file.name, filename: file.name, storage: "managed",
          family: "other", creator: "", language: "", edition, revision, locator: file.name, path: "",
          previous: "", url: "", rights: ["retain", "extract"],
        }, file);
        if (next.some(x => x.preview?.metadata.digest === preview.metadata.digest)) {
          next.push({ file, error: "Repeated file in this batch. Skipped." });
        } else next.push({ file, preview });
      } catch (e) { next.push({ file, error: message(e) }); }
    }
    set(next);
    start(false);
  }
  async function save() {
    start(true);
    for (const entry of entries) {
      if (stop.current) break;
      if (!entry.preview || entry.receipt) continue;
      try {
        const row = await sources.register(root, entry.preview);
        set(items => items.map(x => x === entry ? { ...x, receipt: row.id, error: "" } : x));
      } catch (e) {
        set(items => items.map(x => x === entry ? { ...x, error: message(e) } : x));
      }
    }
    start(false);
  }
  return <section className="space-y-3 border-t border-rule pt-4 text-sm">
    <strong>Managed files with a shared edition</strong>
    <p>Use filenames as titles and locators. Family is Other. Register fanfiction separately under Private reading.</p>
    {!entries.length ? <>
      <Field label="Shared edition"><Input value={edition} disabled={busy} onChange={e => edit(e.target.value)} /></Field>
      <Field label="Shared revision"><Input value={revision} disabled={busy} onChange={e => revise(e.target.value)} /></Field>
      <label className="block"><input type="checkbox" checked={allowed} disabled={busy}
        onChange={e => permit(e.target.checked)} /> Allow retention and extraction for each file</label>
      <Field label="Choose up to 20 files"><input type="file" multiple
        disabled={busy || !edition.trim() || !revision.trim() || !allowed}
        onChange={e => { void review(Array.from(e.target.files ?? [])); e.target.value = ""; }} /></Field>
      {error && <p role="alert">{error}</p>}
    </> : <>
      <p>{edition} / {revision} / retain and extract</p>
      {entries.map((x, i) => <p key={i} className="break-words">{x.file.name} / {x.receipt || x.error ||
        (x.preview?.duplicates.length ? "Possible duplicate" : "Ready")}</p>)}
      <Button disabled={busy || !entries.some(x => x.preview && !x.receipt)} onClick={save}>Register remaining files</Button>
    </>}
    <Button disabled={busy} variant="ghost" onClick={done}>{entries.some(x => x.receipt) ? "Done" : "Cancel batch"}</Button>
  </section>;
}
