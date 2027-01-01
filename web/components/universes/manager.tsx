"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Orbit, Plus } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { BookEvidence, ClaimReview } from "@/components/research/claim-review";
import { Button, buttonClass } from "@/components/ui/button";
import { Page, PageHeader } from "@/components/ui/page";
import { useToast } from "@/components/ui/toast";
import { projectsApi, qk, type Project } from "@/lib/api";
import { universes, type Detail, type Template } from "@/lib/api/universes";
import naruto from "./naruto.json";
import { RuleBuilder, PinnedReview } from "./rule-builder";
import { SchemaEditor } from "./schema-editor";

const blank: Template = { format_version: 1, name: "", description: "", aliases: [] };
const field = "mt-1 block w-full rounded-lg border border-rule bg-paper px-3 py-2 text-sm text-ink";
const panel = "min-w-0 space-y-4 rounded-xl border border-rule bg-sheet p-5";
const key = ["universes"];

export function UniverseManager() {
  const requested = useSearchParams().get("book");
  const client = useQueryClient();
  const toast = useToast();
  const [selected, select] = useState("");
  const [draft, edit] = useState<{ config: Template; base?: Detail } | null>(null);
  const books = useQuery({ queryKey: qk.projects, queryFn: projectsApi.list });
  const library = useQuery({ queryKey: key, queryFn: universes.list });
  const releases = library.data ?? [];
  const latest = releases.filter(r => !releases.some(x => x.universe_id === r.universe_id && x.number > r.number));
  const book = books.data?.find(p => p.id === requested);
  const active = selected || book?.universe?.release_id || latest[0]?.id;
  const detail = useQuery({ queryKey: [...key, active], queryFn: () => universes.get(active!), enabled: !!active });
  const current = detail.data;
  const create = useMutation({
    mutationFn: async (file: File) => {
      if (file.size > 1024 * 1024) throw new Error("Choose a JSON template under 1 MiB.");
      return universes.validate(JSON.parse(await file.text()));
    },
    onSuccess: config => edit({ config }),
    onError: (e: Error) => toast(e.message, "error"),
  });
  const save = useMutation({
    mutationFn: (config: Template) => universes.save(config, draft?.base),
    onSuccess: async row => {
      client.setQueryData([...key, row.id], row);
      await client.invalidateQueries({ queryKey: key, exact: true });
      select(row.id);
      edit(null);
      toast("Saved " + row.config.name + " v" + row.number, "success");
    },
  });
  async function published(row: Detail) {
    client.setQueryData([...key, row.id], row);
    await client.invalidateQueries({ queryKey: key, exact: true });
    select(row.id);
    await client.invalidateQueries({ queryKey: qk.projects });
    toast("Published v" + row.number, "success");
  }
  return <Page>
    <PageHeader eyebrow="Workspace" title="Universes"
      description="Build a shared reference library. Each book can stay standalone or use one specific release." />
    <div className="mt-8 grid items-start gap-6 text-sm text-body md:grid-cols-[15rem_minmax(0,1fr)]">
      <fieldset className="min-w-0 space-y-3" disabled={!!draft || create.isPending}>
        <legend className="label mb-3">Your libraries</legend>
        {library.isPending && <p>Loading libraries...</p>}
        {library.isError && <p role="alert">Could not load libraries.</p>}
        {latest.map(r => <button key={r.universe_id} type="button"
          aria-pressed={r.universe_id === current?.universe_id} onClick={() => select(r.id)}
          className="flex w-full items-center gap-2 rounded-lg border border-rule p-3 text-left hover:bg-sheet aria-pressed:border-gall aria-pressed:bg-sheet">
          <Orbit size={17} className="shrink-0 text-gall" /><span className="min-w-0 flex-1 truncate font-semibold">{r.name}</span>
          <span className="text-xs text-muted">v{r.number}</span>
        </button>)}
        <Button className="w-full" onClick={() => edit({ config: blank })}><Plus size={16} /> New universe</Button>
        <Button className="w-full" variant="secondary" onClick={() => edit({ config: naruto })}>Use Naruto template</Button>
        <label className="block text-xs font-semibold">Import JSON template
          <input className="mt-2 block w-full text-xs" type="file" accept=".json,application/json"
            onChange={e => { const file = e.target.files?.[0]; if (file) create.mutate(file); e.target.value = ""; }} />
        </label>
      </fieldset>
      {draft ? <Editor initial={draft.config} editing={!!draft.base} error={save.error?.message}
        busy={save.isPending} cancel={() => { save.reset(); edit(null); }} save={save.mutate} /> :
        current ? <div className="min-w-0 space-y-5">
          <section className={panel}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="break-words font-display text-2xl font-bold text-ink">{current.config.name}</h2>
              <select aria-label="Release" className="rounded-lg border border-rule bg-paper p-2" value={active}
                onChange={e => select(e.target.value)}>
                {releases.filter(r => r.universe_id === current.universe_id).map(r =>
                  <option key={r.id} value={r.id}>Release v{r.number}</option>)}
              </select>
            </div>
            {current.config.description && <p className="whitespace-pre-wrap break-words">{current.config.description}</p>}
            <p className="text-xs text-muted">Library {current.universe_id} / {books.data?.filter(p => p.universe?.release_id === current.id).length ?? 0} books on this release</p>
            <h3 className="label">Terminology</h3>
            {!current.config.aliases.length && <p>No aliases yet.</p>}
            <dl className="divide-y divide-rule">{current.config.aliases.map(a =>
              <div key={a.alias} className="grid grid-cols-2 gap-3 break-words py-2">
                <dt>{a.alias}</dt><dd className="font-semibold text-ink">{a.target}</dd>
              </div>)}</dl>
            <div className="flex flex-wrap gap-2">
              {latest.some(r => r.id === current.id) &&
                <Button size="sm" variant="secondary" onClick={() => edit({ config: current.config, base: current })}>Edit as new release</Button>}
              <a className={buttonClass({ variant: "secondary", size: "sm" })} download={"universe-v" + current.number + ".json"}
                href={"data:application/json;charset=utf-8," + encodeURIComponent(JSON.stringify(current.config, null, 2))}>Export template</a>
            </div>
          </section>
          <ClaimReview key={"claims-" + current.id} release={current} saved={published} />
          <SchemaEditor key={"structure-" + current.id} release={current} releases={releases.filter(r => r.universe_id === current.universe_id)}
            saved={published} />
          <RuleBuilder key={"rules-" + current.id} id={current.id}
            latest={latest.some(r => r.id === current.id)} saved={published} />
          {books.isError && <p role="alert">Could not load books.</p>}
          {books.data && <Membership key={current.id} books={books.data} initial={book?.id} release={current}
            select={select} />}
        </div> :
        <div className={panel}>{detail.isError ? "Release unavailable. Refresh the library." :
          active || library.isPending ? "Loading release..." : "Start with a blank universe, a template or your own JSON file. You can review and edit it before saving."}</div>}
    </div>
  </Page>;
}

function Editor({ initial, editing, busy, error, cancel, save }: {
  initial: Template; editing: boolean; busy: boolean; error?: string; cancel: () => void; save: (config: Template) => void;
}) {
  const [draft, set] = useState(initial);
  return <form onSubmit={e => { e.preventDefault(); save(draft); }}>
    <fieldset className={panel} disabled={busy}>
      <h2 className="font-display text-2xl font-bold text-ink">{editing ? "New release" : "Create universe"}</h2>
      <p>Only configuration is saved. Existing books keep their current release. These labels are author terminology and carry no canon authority.</p>
      <label className="block">Universe name<input required maxLength={120} className={field} value={draft.name}
        onChange={e => set({ ...draft, name: e.target.value })} /></label>
      <label className="block">Description<textarea className={field} rows={3} maxLength={2000} value={draft.description}
        onChange={e => set({ ...draft, description: e.target.value })} /></label>
      {draft.aliases.map((a, i) => <div key={i} className="flex flex-wrap items-end gap-2">
        {(["alias", "target"] as const).map(k => <label key={k} className="min-w-28 flex-1">{k === "alias" ? "Alias" : "Preferred name"} {i + 1}
          <input required className={field} maxLength={k === "alias" ? 120 : 160} value={a[k]}
            onChange={e => set({ ...draft, aliases: draft.aliases.map((row, j) => j === i ? { ...a, [k]: e.target.value } : row) })} />
        </label>)}
        <Button variant="ghost" type="button" aria-label={"Remove alias " + (i + 1)}
          onClick={() => set({ ...draft, aliases: draft.aliases.filter((_, j) => i !== j) })}>Remove</Button>
      </div>)}
      <Button variant="secondary" type="button" disabled={draft.aliases.length >= 200}
        onClick={() => set({ ...draft, aliases: [...draft.aliases, { alias: "", target: "" }] })}>Add alias</Button>
      {error && <p role="alert" className="text-fail">{error}</p>}
      <div className="flex gap-2">
        <Button type="submit">{editing ? "Save new release" : "Create universe"}</Button>
        <Button type="button" variant="ghost" onClick={cancel}>Cancel</Button>
      </div>
    </fieldset>
  </form>;
}

function Membership({ books, initial, release, select }: {
  books: Project[]; initial?: string; release: Detail; select: (id: string) => void;
}) {
  const [id, set] = useState(initial ?? "");
  const project = books.find(book => book.id === id);
  return <section className={panel}>
    <h2 className="font-display text-xl font-semibold text-ink">Book membership</h2>
    <label className="block">Writing project
      <select className={field} value={id} onChange={e => set(e.target.value)}>
        <option value="">Choose one book</option>
        {books.map(p => <option value={p.id} key={p.id}>{p.title} / {p.universe ? p.universe.name + " v" + p.universe.number : "Standalone"}</option>)}
      </select>
    </label>
    {project && <Decision key={project.id + project.universe?.release_id} book={project} release={release} select={select} />}
  </section>;
}

function Decision({ book, release, select }: { book: Project; release: Detail; select: (id: string) => void }) {
  const client = useQueryClient();
  const toast = useToast();
  const pin = book.universe;
  const [alias, setAlias] = useState("");
  const lookup = useMutation({ mutationFn: () => universes.resolve(book.id, alias) });
  const preview = useMutation({ mutationFn: (target: string | null) => universes.preview(book.id, target) });
  const apply = useMutation({ mutationFn: universes.apply,
    onSuccess: () => toast("Book membership updated", "success"),
    onSettled: () => Promise.all([client.invalidateQueries({ queryKey: qk.projects }),
      client.invalidateQueries({ queryKey: qk.project(book.id), exact: true })]),
  });
  const review = preview.data;
  if (pin && pin.universe_id !== release.universe_id) return <>
    <p>This book belongs to {pin.name}. Unlink it there before choosing a different library.</p>
    <Button variant="secondary" onClick={() => select(pin.release_id)}>Open linked release</Button>
  </>;
  return <>
    {pin && <BookEvidence pid={book.id} />}
    {pin && <PinnedReview project={book.id} number={pin.number} />}
    {pin && <form className="space-y-2" onSubmit={e => { e.preventDefault(); lookup.mutate(); }}>
      <label className="block">Look up an alias in {pin.name} v{pin.number}
        <input required className={field} maxLength={120} value={alias} onChange={e => { lookup.reset(); setAlias(e.target.value); }} />
      </label>
      <Button size="sm" variant="secondary" type="submit">Resolve alias</Button>
      {lookup.data && <p role="status">{lookup.data.release_id === pin.release_id ? lookup.data.target ?? "No match in this release." : "Book link changed. Refresh to check again."}</p>}
      {lookup.error && <p role="alert">{lookup.error.message}</p>}
    </form>}
    {!review ? <div className="flex flex-wrap gap-2">
      {pin?.release_id !== release.id && <Button disabled={preview.isPending} onClick={() => preview.mutate(release.id)}>
        {pin ? "Preview release change" : "Preview link"}</Button>}
      {pin && <Button variant="secondary" disabled={preview.isPending} onClick={() => preview.mutate(null)}>Preview unlink</Button>}
    </div> : <div className="space-y-3 rounded-lg border border-rule bg-paper p-4">
      <strong>{review.title} / {review.before} &rarr; {review.after}</strong>
      <p>Only this link changes. All {review.chapters} chapters and {review.entries} Codex entries stay private to this book. Other books and permissions stay unchanged.</p>
      <div className="flex gap-2">
        <Button disabled={apply.isPending || apply.isError} onClick={() => apply.mutate(review)}>Confirm change</Button>
        <Button variant="ghost" disabled={apply.isPending} onClick={() => { preview.reset(); apply.reset(); }}>Cancel</Button>
      </div>
    </div>}
    {(preview.error || apply.error) && <p role="alert">{(preview.error ?? apply.error)?.message}</p>}
  </>;
}
