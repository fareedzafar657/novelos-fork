"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { BatchReview, BulkFiles } from "@/components/transfer/batch-review";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { Page, PageHeader } from "@/components/ui/page";
import { projectsApi, qk } from "@/lib/api";
import { purposes, sources, type Purpose, type Receipt, type Source } from "@/lib/api/sources";
import { useHydrated } from "@/lib/use-hydrated";
import { universes } from "@/lib/api/universes";

const field = "block w-full rounded-lg border border-rule bg-paper px-3 py-2 text-sm text-ink";
const panel = "min-w-0 space-y-4 rounded-xl border border-rule bg-sheet p-5";
const families = ["manga", "guide", "wiki", "official", "fan compilation", "original", "other"];

export function SourceInbox() {
  const books = useQuery({ queryKey: qk.projects, queryFn: projectsApi.list });
  const libraries = useQuery({ queryKey: ["universes"], queryFn: universes.list });
  const ready = useHydrated();
  const [purpose, choose] = useState<Purpose | "">("");
  const [owner, select] = useState("");
  const library = purpose === "candidate";
  const options = library
    ? [...new Map(libraries.data?.map(r => [r.universe_id, r.name])).entries()]
    : (books.data ?? []).map(b => [b.id, b.title]);
  const root = "/sources/" + (library ? "library/" : "book/") + owner;
  return <Page>
    <PageHeader eyebrow="Workspace" title="Source inbox"
      description="Register one source at a time. Nothing here creates chapters, publishes canon, trains a voice or sends content to AI."
      actions={<Link className="text-sm underline" href="/">Back to books</Link>} />
    <div className="my-6 grid gap-4 sm:grid-cols-2">
      <Field label="Intended use"><select className={field} disabled={!ready} value={purpose} onChange={e => {
        choose(e.target.value as Purpose); select("");
      }}>
        <option value="">{ready ? "Choose a purpose" : "Loading purposes…"}</option>
        {Object.entries(purposes).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></Field>
      {purpose && <Field label={library ? "Universe library" : "Writing project"}>
        <select className={field} value={owner} onChange={e => select(e.target.value)}>
          <option value="">Choose a destination</option>
          {options.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </Field>}
    </div>
    {(books.error || libraries.error) && <p role="alert">Could not load destinations.</p>}
    {purpose && !options.length && !books.isPending && !libraries.isPending &&
      <Link className="underline" href={library ? "/universes" : "/"}>Create a {library ? "universe" : "book"} first</Link>}
    {purpose && owner && <Inventory key={root + purpose} root={root} purpose={purpose}
      name={options.find(([id]) => id === owner)?.[1] ?? ""} />}
  </Page>;
}

function Inventory({ root, purpose, name }: { root: string; purpose: Purpose; name: string }) {
  const client = useQueryClient();
  const queryKey = ["sources", root];
  const list = useQuery({ queryKey, queryFn: () => sources.list(root), gcTime: 0 });
  const rows = list.data?.filter(r => r.destination === purpose) ?? [];
  const [version, reset] = useState(0);
  const refresh = () => client.invalidateQueries({ queryKey });
  return <>
    <BatchReview root={root} rows={rows} refresh={refresh} />
    <div className="grid items-start gap-6 md:grid-cols-[3fr_2fr]">
    <Registration key={version} {...{ root, purpose, name, rows }} cancel={() => reset(version + 1)}
      done={() => { reset(version + 1); void refresh(); }} />
    <section className="min-w-0 space-y-3">
      <h2 className="font-display text-xl font-bold">Receipts ({rows.length})</h2>
      {list.error && <p role="alert">{list.error.message}</p>}
      {list.isSuccess && !rows.length && <p className="text-sm text-body">No registrations for this purpose yet.</p>}
      {rows.map(row => <RecordCard key={row.id} {...{ row, root, refresh }} />)}
    </section>
  </div></>;
}

function Registration({ root, purpose, name, rows, cancel, done }: {
  root: string; purpose: Purpose; name: string; rows: Receipt[]; cancel: () => void; done: () => void;
}) {
  const voice = purpose === "voice";
  const reading = purpose === "reading";
  const [data, set] = useState<Source>({
    destination: purpose, family: voice ? "original" : reading ? "fanfiction" : "other", title: "",
    creator: "", language: "", edition: "", revision: "", locator: "", previous: "", url: "",
    storage: "reference", filename: "", path: "", rights: [],
  });
  const [file, pick] = useState<File>();
  const preview = useMutation({ mutationFn: () => sources.preview(root, data, file) });
  const save = useMutation({ mutationFn: () => sources.register(root, preview.data!), onSuccess: done });
  const input = (key: Exclude<keyof Source, "rights">, label: string, required = true) =>
    <Field label={label}><Input required={required} maxLength={500} value={data[key]}
      onChange={e => set({ ...data, [key]: e.target.value })} /></Field>;
  const managed = data.storage === "managed";
  const wiki = data.storage === "wiki";
  const rights = wiki ? ["fetch", "retain", "extract", "translate"] : [managed ? "retain" : "inspect", ...(voice ? ["style"] : reading ? [] : ["extract", "quote", "embed", ...(managed ? ["vision", "translate"] : [])])];
  return <section className={panel}>
    <h2 className="font-display text-xl font-bold">{preview.data ? "Review registration" : "New source"}</h2>
    <p className="text-sm text-body">{purposes[purpose]} / {name}</p>
    {preview.data ? <>
      <Summary data={data} />
      {!!preview.data.duplicates.length && <p role="status" className="text-warn">Possible duplicate in this destination. Registering adds a separate receipt.</p>}
      <div className="flex flex-wrap gap-2">
        <Button disabled={save.isPending} onClick={() => save.mutate()}>Confirm registration</Button>
        <Button variant="secondary" disabled={save.isPending} onClick={() => { preview.reset(); save.reset(); }}>Edit</Button>
        <Button variant="ghost" disabled={save.isPending} onClick={cancel}>Cancel</Button>
      </div>
    </> : <form onSubmit={e => { e.preventDefault(); preview.mutate(); }}>
      <fieldset className="min-w-0 space-y-4" disabled={preview.isPending}>
        {input("title", "Source title")}
        <Field label="Source family"><select className={field} value={data.family}
          onChange={e => set({ ...data, family: e.target.value, ...(wiki ? { storage: "reference", rights: [] } : {}) })}>
          {(voice ? ["original"] : reading ? ["fanfiction", ...families] : families).map(f => <option key={f}>{f}</option>)}
        </select></Field>
        <div className="grid gap-3 sm:grid-cols-2">
          {input("creator", voice ? "Author" : "Creator (optional)", voice)}
          {input("language", "Language (optional)", false)}
          {input("edition", "Edition")}{input("revision", "Revision")}
        </div>
        {rows.length > 0 && <Field label="Revision of"><select className={field} value={data.previous}
          onChange={e => set({ ...data, previous: e.target.value })}>
          <option value="">Independent source</option>
          {rows.map(r => <option key={r.id} value={r.id}>{r.title} / {r.revision} / {r.id}</option>)}
        </select></Field>}
        {input("locator", "Locator (chapter, page order or selected spans)")}
        {input("url", wiki ? "Permanent HTTPS URL with ?oldid= matching Revision" : "Single URL (optional, never fetched)", wiki)}
        <Field label="Storage"><select className={field} value={data.storage} onChange={e => {
          pick(undefined); set({ ...data, storage: e.target.value, rights: [], filename: "", path: "" });
        }}>
          <option value="reference">Reference only</option><option value="managed">Managed copy</option>
          <option value="external">External file</option>
          {data.family === "wiki" && !reading && !voice && <option value="wiki">Wiki revision</option>}
        </select></Field>
        {managed && <Field label="Local file (up to 25 MB)"><input className={field} type="file" required
          onChange={e => { const f = e.target.files?.[0]; pick(f); set({ ...data, filename: f?.name ?? "" }); }} /></Field>}
        {data.storage === "external" && input("path", "Path relative to configured source folder")}
        {data.storage === "reference" ? <p className="text-sm">Only this citation will be stored.</p> : <>
          <p className="text-sm">{wiki ? "Registration saves permissions only. Running extraction later contacts the site and stores its text." : managed ? "Preview sends a fingerprint. Confirmation uploads the file." :
            "Preview reads the external file to verify its identity."} Select permitted uses.</p>
          <div className="flex flex-wrap gap-3">{rights.map((right, i) => <label key={right} className="text-sm">
            <input type="checkbox" required={(wiki && i < 3) || !i} checked={data.rights.includes(right)} onChange={e => set({
              ...data, rights: e.target.checked ? [...data.rights, right] : data.rights.filter(r => r !== right),
            })} /> {right}{((wiki && i < 3) || !i) && " (required)"}
          </label>)}</div>
        </>}
        {data.rights.includes("vision") && <p className="text-sm">Vision also requires extraction. Each model request needs separate approval for the selected region.</p>}
        {data.rights.includes("translate") && <p className="text-sm">Allow model translation of extracted text with separate confirmation for each request.</p>}
        <Button type="submit" disabled={preview.isPending}>Preview source</Button>
        <Button variant="ghost" onClick={cancel}>Cancel</Button>
      </fieldset>
    </form>}
    {!reading && !voice && !preview.data && !preview.isPending &&
      <BulkFiles root={root} purpose={purpose} done={done} />}
    {(preview.error || save.error) && <p role="alert">{(preview.error || save.error)?.message}</p>}
  </section>;
}

function Summary({ data }: { data: Source }) {
  return <div className="space-y-1 break-words text-sm text-body">
    <strong className="text-ink">{data.title}</strong>
    <p>{[data.family, data.creator, data.language, data.edition, data.revision].filter(Boolean).join(" / ")}</p>
    <p>{data.locator}</p><p>{data.url}</p>
    <p>{data.storage} {data.filename || data.path} / {data.rights.join(", ") || "no content rights"}</p>
    {data.previous && <p>Revision of {data.previous}</p>}
  </div>;
}

function RecordCard({ row, root, refresh }: { row: Receipt; root: string; refresh: () => void }) {
  const [path, set] = useState("");
  const check = useMutation({ mutationFn: () => sources.check(root, row.id, path), onSuccess: refresh });
  const remove = useMutation({ mutationFn: () => sources.remove(root, row.id), onSuccess: refresh });
  return <article className={panel}>
    <Summary data={row} />
    <p className="text-xs text-muted">{row.id} / {new Date(row.created_at).toLocaleDateString()}</p>
    {row.storage === "external" && <>
      <Field label="New path if moved"><Input value={path} onChange={e => set(e.target.value)} /></Field>
      <Button variant="secondary" disabled={check.isPending} onClick={() => check.mutate()}>{path ? "Verify and relink" : "Check location"}</Button>
      {check.data && <p role="status">{check.data.status}</p>}
    </>}
    {row.destination === "reading" && row.family === "fanfiction" && <p>
      <Link className="underline" href={"/p/" + row.scope.slice(5) + "/research"}>Open private references in Research</Link>
    </p>}
    <Button variant="ghost" disabled={remove.isPending} onClick={() => {
      if (confirm(row.destination === "reading"
        ? "Remove this receipt, private notes and linked proposals? The last grant also removes the managed copy."
        : "Remove this receipt? The last grant also removes the managed copy. External files stay intact.")) remove.mutate();
    }}>Remove receipt</Button>
    {(remove.error || check.error) && <p role="alert">{(remove.error || check.error)?.message}</p>}
  </article>;
}
