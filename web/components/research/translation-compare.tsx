"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, Input, Textarea, inputClass } from "@/components/ui/field";
import { Page, PageHeader } from "@/components/ui/page";
import { projectsApi, qk } from "@/lib/api";
import { bookApi } from "@/lib/api/book";
import { languages, type Profile, type Workspace, type Term, type Comparison } from "@/lib/api/languages";
import { sources, type Receipt } from "@/lib/api/sources";
import { universes } from "@/lib/api/universes";

const panel = "my-5 min-w-0 space-y-4 rounded-xl border border-rule bg-sheet p-5 text-sm";
const select = inputClass + " h-10";
const grid = "grid gap-3 sm:grid-cols-2";
const blank: Term = { kind: "name", original: "", preferred: "", aliases: [], romanization: "", speaker: "", listener: "", note: "" };
const kinds = ["name", "ability", "address", "honorific", "idiom", "speech", "invented", "other"];

export function TranslationCompare() {
  const books = useQuery({ queryKey: qk.projects, queryFn: projectsApi.list });
  const libraries = useQuery({ queryKey: ["universes"], queryFn: universes.list });
  const [scope, choose] = useState("");
  const url = "/sources/" + scope + "/language";
  const info = useQuery({ queryKey: [url], queryFn: () => languages.get(url), enabled: !!scope, gcTime: 0,
    refetchOnWindowFocus: false });
  return <Page>
    <PageHeader eyebrow="Workspace" title="Languages"
      description="Compare editions, keep alternative readings and set terminology for one book or library. Original text stays unchanged."
      actions={<Link className="text-sm underline" href="/sources">Source inbox</Link>} />
    <div className="mt-6 max-w-lg">
      <Field label="Translation workspace"><select className={select} value={scope} onChange={e => choose(e.target.value)}>
        <option value="">Choose a book or library</option>
        <optgroup label="Books">{books.data?.map(b => <option key={b.id} value={"book/" + b.id}>{b.title}</option>)}</optgroup>
        <optgroup label="Universe libraries">{Array.from(new Map(libraries.data?.map(r => [r.universe_id, r.name])))
          .map(([id, name]) => <option key={id} value={"library/" + id}>{name}</option>)}</optgroup>
      </select></Field>
    </div>
    {(info.error || books.error || libraries.error) && <p role="alert">Could not load language settings.</p>}
    {scope && info.data && <Desk key={scope} url={url} scope={scope} info={info.data} />}
  </Page>;
}

function Desk({ url, scope, info }: { url: string; scope: string; info: Workspace }) {
  const book = scope.startsWith("book/") ? scope.slice(5) : "";
  const root = "/sources/" + scope;
  const receipts = useQuery({ queryKey: ["sources", root], queryFn: () => sources.list(root), gcTime: 0 });
  const rows = receipts.data?.filter(r => r.ready && r.rights.includes("extract")) ?? [];
  const [offset, move] = useState(0);
  const qc = useQueryClient();
  const history = useQuery({ queryKey: [url, "history", offset], queryFn: () => languages.history(url, offset), gcTime: 0 });
  const refresh = () => {
    move(0);
    void qc.invalidateQueries({ queryKey: [url, "history"] });
    void qc.invalidateQueries({ queryKey: ["evidence", root, "history"] });
  };
  return <>
    <Preferences key={info.profile.revision} {...{ url, info }} book={!!book} refresh={refresh} />
    <Compare key={scope} {...{ url, info, book, rows, refresh }} />
    {(receipts.error || history.error) && <p role="alert">Could not load sources or previous readings.</p>}
    <h2 className="font-display text-2xl font-bold">Saved alternatives</h2>
    {history.data?.map(entry => <Pair key={entry.id} {...{ url, entry, refresh }} />)}
    {history.data?.length === 0 && <p className="mt-2 text-sm">No alternatives on this page.</p>}
    {offset > 0 && <Button variant="secondary" onClick={() => move(offset - 20)}>Newer</Button>}
    {history.data?.length === 20 && <Button variant="secondary" onClick={() => move(offset + 20)}>Older</Button>}
  </>;
}

function Preferences({ url, info, book, refresh }: { url: string; info: Workspace; book: boolean; refresh: () => void }) {
  const qc = useQueryClient();
  const [config, edit] = useState(info.profile);
  const save = useMutation({ mutationFn: () => languages.save(url, config), onSuccess: profile => {
    qc.setQueryData([url], { ...info, profile }); refresh();
  } });
  const change = (i: number, patch: Partial<Term>) => edit({ ...config,
    terms: config.terms.map((t, n) => n === i ? { ...t, ...patch } : t) });
  return <details className={panel}>
    <summary className="cursor-pointer font-semibold">Language preferences and glossary ({config.terms.length}) / version {info.profile.revision}</summary>
    <p>Use language codes such as en, ja or fr-CA. A receipt keeps its recorded language. Choose Use saved languages to update an open comparison.</p>
    <div className="grid gap-3 sm:grid-cols-3">
      {(["source", "research", "manuscript"] as (keyof Pick<Profile, "source" | "research" | "manuscript">)[]).map(k =>
        <Field key={k} label={k[0].toUpperCase() + k.slice(1) + " language"}>
          <Input value={config[k]} onChange={e => edit({ ...config, [k]: e.target.value })} /></Field>)}
    </div>
    {book && <label className="block"><input type="checkbox" checked={config.prose}
      onChange={e => edit({ ...config, prose: e.target.checked })} /> Include the manuscript language and matching book glossary entries in writing agent prompts where access permits</label>}
    {!!info.aliases.length && <details><summary>Pinned universe aliases ({info.aliases.length})</summary>
      {info.aliases.map(a => <p key={a.alias}>{a.alias} → {a.target}</p>)}</details>}
    {config.terms.map((t, i) => <fieldset className={grid + " border-t border-rule pt-4"} key={i}>
      <Field label="Category"><select className={select} value={t.kind} onChange={e => change(i, { kind: e.target.value })}>
        {kinds.map(k => <option key={k}>{k}</option>)}</select></Field>
      {(["original", "preferred", "romanization", "speaker", "listener", "note"] as const).map(k =>
        <Field key={k} label={k === "note" ? "Cultural context or usage" : k[0].toUpperCase() + k.slice(1)}>
          <Input value={t[k]} onChange={e => change(i, { [k]: e.target.value })} /></Field>)}
      <Field label="Variants (comma separated)"><Input value={t.aliases.join(",")}
        onChange={e => change(i, { aliases: e.target.value ? e.target.value.split(",") : [] })} /></Field>
      <Button variant="ghost" onClick={() => edit({ ...config, terms: config.terms.filter((_, n) => n !== i) })}>Remove term</Button>
    </fieldset>)}
    <div className="flex flex-wrap gap-2">
      <Button variant="secondary" onClick={() => edit({ ...config, terms: [...config.terms, blank] })}>Add term</Button>
      <Button disabled={save.isPending} onClick={() => save.mutate()}>Save preferences</Button>
    </div>
    {save.error && <p role="alert">{save.error.message}</p>}
  </details>;
}

function Edition({ url, rows, label, id, unit, choose }: {
  url: string; rows: Receipt[]; label: string; id: string; unit: string; choose: (id: string, unit: string) => void;
}) {
  const list = useQuery({ queryKey: [url, "units", id], queryFn: () => languages.units(url, id), enabled: !!id, gcTime: 0 });
  const selected = list.data?.find(u => u.unit === unit);
  return <>
    <Field label={label + " edition"}><select className={select} value={id} onChange={e => choose(e.target.value, "")}>
      <option value="">Choose an extracted receipt</option>
      {rows.map(r => <option key={r.id} value={r.id}>{r.title} / {r.edition} / {r.revision} / {r.language} / {r.locator}</option>)}
    </select></Field>
    <Field label={label + " unit"}><select className={select} value={unit} onChange={e => choose(id, e.target.value)}>
      <option value="">Select a passage or panel</option>
      {list.data?.map(u => <option key={u.unit} value={u.unit}>{u.locator} / {u.unit} {u.status}</option>)}
    </select></Field>
    {selected && <div className="max-h-64 overflow-auto whitespace-pre-wrap break-words">{selected.text}
      {selected.translation && <p className="mt-2 text-body">Panel alternative / {selected.translation}</p>}</div>}
    {list.error && <p role="alert">{list.error.message}</p>}
    {!rows.length && <p>Extract a managed research copy or an approved wiki revision in Source inbox first.</p>}
  </>;
}

function Compare({ url, info, book, rows, refresh }: {
  url: string; info: Workspace; book: string; rows: Receipt[]; refresh: () => void;
}) {
  const [mode, setMode] = useState(book ? "passage" : "edition");
  const [method, setMethod] = useState("manual");
  const [source, from] = useState(info.profile.source);
  const [target, to] = useState(book ? info.profile.manuscript : info.profile.research);
  const [speaker, speak] = useState("");
  const [listener, address] = useState("");
  const [text, type] = useState("");
  const [alternative, translate] = useState("");
  const [note, annotate] = useState("");
  const [origin, pick] = useState({ receipt: "", unit: "" });
  const [reference, align] = useState({ receipt: "", unit: "" });
  const [number, selectChapter] = useState(0);
  const chapters = useQuery({ queryKey: [url, "chapters"], queryFn: () => bookApi.chapters(book), enabled: mode === "chapter" });
  const chapter = useQuery({ queryKey: [url, number], queryFn: () => bookApi.chapter(book, number),
    enabled: mode === "chapter" && !!number, gcTime: 0, refetchOnWindowFocus: false });
  const edition = mode === "edition";
  const original = useQuery({ queryKey: [url, "units", origin.receipt], queryFn: () => languages.units(url, origin.receipt),
    enabled: edition && !!origin.receipt, gcTime: 0 });
  const passage = text || (edition ? original.data?.find(u => u.unit === origin.unit)?.text : mode === "chapter" ? chapter.data?.text : "");
  const lookup = useMutation({ mutationFn: () => languages.lookup(url, passage || "", speaker, listener) });
  const routes = info.routes.filter(r => edition ? r.source && rows.some(row =>
    row.id === origin.receipt && row.rights.includes("translate")) : r.manuscript);
  const route = routes.find(r => method === "model/" + r.provider);
  const save = useMutation({ mutationFn: () => languages.compare(url, {
    source, target, revision: info.profile.revision, speaker, listener, passage: text, note,
    ...(mode === "chapter" ? { chapter: chapter.data?.id, chapter_revision: chapter.data?.revision } : {}),
    ...(edition ? { origin } : {}),
    ...(method === "manual" ? { alternative } : method === "reference" ? { reference } :
      { provider: route?.provider, model: route?.model, confirmed: true }),
  }), onSuccess: () => { translate(""); annotate(""); refresh(); } });
  return <section className={panel}>
    <h2 className="font-display text-xl font-bold">Compare translations</h2>
    <div className="flex flex-wrap items-end gap-3">
      <Button variant="ghost" onClick={() => {
        from(info.profile.source); to(edition ? info.profile.research : info.profile.manuscript);
      }}>Use saved languages</Button>
      <Field label="From"><Input value={source} onChange={e => from(e.target.value)} /></Field>
      <Button variant="secondary" onClick={() => { from(target); to(source); }}>Swap languages</Button>
      <Field label="To"><Input value={target} onChange={e => to(e.target.value)} /></Field>
    </div>
    <div className={grid}>
      <div className="min-w-0 space-y-3">
        <Field label="Original material"><select className={select} value={mode} onChange={e => {
          setMode(e.target.value); setMethod("manual"); type(""); lookup.reset();
          to(e.target.value === "edition" ? info.profile.research : info.profile.manuscript);
        }}>
          {book && <><option value="passage">Author passage</option><option value="chapter">Book chapter</option></>}
          <option value="edition">Source edition</option>
        </select></Field>
        {mode === "chapter" && <>
          <Field label="Chapter"><select className={select} value={number} onChange={e => {
            selectChapter(Number(e.target.value)); type(""); lookup.reset();
          }}><option value={0}>Select chapter</option>
            {chapters.data?.map(c => <option key={c.id} value={c.number}>{c.number} / {c.title}</option>)}</select></Field>
          <p className="max-h-64 overflow-auto whitespace-pre-wrap break-words">{chapter.data?.text}</p>
          {(chapter.error || chapters.error) && <p role="alert">Could not load chapter.</p>}
        </>}
        {edition && <Edition {...{ url, rows, id: origin.receipt, unit: origin.unit }} label="Original"
          choose={(receipt, unit) => { pick({ receipt, unit }); type(""); lookup.reset(); }} />}
        <Field label={mode === "passage" ? "Original passage" : "Exact excerpt (leave blank for all)"}>
          <Textarea rows={5} value={text} onChange={e => { type(e.target.value); lookup.reset(); }} /></Field>
      </div>
      <div className="min-w-0 space-y-3">
        <Field label="Translation method"><select className={select} value={method} onChange={e => setMethod(e.target.value)}>
          <option value="manual">Enter an alternative</option><option value="reference">Align another edition</option>
          {routes.map(r => <option key={r.provider} value={"model/" + r.provider}>{r.provider} / {r.model} / {r.billing}</option>)}
        </select></Field>
        {method === "reference" && <Edition {...{ url, rows, id: reference.receipt, unit: reference.unit }} label="Reference"
          choose={(receipt, unit) => align({ receipt, unit })} />}
        {method === "manual" && <Field label="Translation"><Textarea rows={5} value={alternative}
          onChange={e => translate(e.target.value)} /></Field>}
        {!routes.length && <p className="text-body">Model translation needs a connection and translation approval in Settings. Source receipts also need the translate permission.</p>}
        <Field label="Translator or context note"><Input value={note} onChange={e => annotate(e.target.value)} /></Field>
      </div>
    </div>
    <div className={grid}>
      <Field label="Current speaker"><Input value={speaker} onChange={e => { speak(e.target.value); lookup.reset(); }} /></Field>
      <Field label="Addressed to"><Input value={listener} onChange={e => { address(e.target.value); lookup.reset(); }} /></Field>
    </div>
    <div className="flex flex-wrap gap-2">
      <Button variant="secondary" disabled={!passage || lookup.isPending} onClick={() => lookup.mutate()}>Check terms</Button>
      <Button disabled={!passage || save.isPending || (mode === "chapter" && !chapter.data) || (edition && !origin.unit)
        || (method === "manual" ? !alternative.trim() : method === "reference" ? !reference.unit : !route)}
        onClick={() => {
          if (route && !confirm("Send the original selection, speaker context and matching glossary terms to " +
            route.provider + " / " + route.model + "? " + (route.fixed ? "Fixed estimate $" + route.fixed / 1000000 :
              route.billing === "metered" ? "Per million tokens in/out $" + route.input_rate/1000000 + " / $" + route.output_rate/1000000 : route.billing))) return;
          save.mutate();
        }}>{save.isPending ? "Saving…" : route ? "Translate and save" : "Save alternative"}</Button>
    </div>
    {(lookup.error || save.error) && <p role="alert">{(lookup.error || save.error)?.message}</p>}
    {lookup.data?.length === 0 && <p>No glossary matches.</p>}
    {lookup.data?.map(h => <div key={h.match} className="break-words">
      <strong>{h.ambiguous ? "Ambiguous" : "Match"} / {h.match}</strong>
      {h.choices.map((c, i) => <p key={i}>{c.original} → {c.preferred} {c.romanization} {c.note}</p>)}
    </div>)}
  </section>;
}

export function Pair({ url, entry: e, refresh }: { url: string; entry: Comparison; refresh: () => void }) {
  const [revision, revise] = useState(e.alternative);
  const [reason, setReason] = useState("");
  const review = useMutation({
    mutationFn: () => languages.review(url, e.id, revision, reason.trim()),
    onSuccess: refresh,
  });
  const remove = useMutation({ mutationFn: () => languages.remove(url, e.id), onSuccess: refresh });
  const label = (o: Comparison["origin"]) => [o.title, o.edition, o.revision, o.language, o.creator,
    o.locator, o.position, o.unit, o.box?.join(", "), o.review].filter(v => v != null && v !== "").join(" / ");
  return <article className={panel + " break-words"}>
    <div className="flex flex-wrap justify-between gap-2">
      <strong>{e.source} → {e.target} / {new Date(e.created_at).toLocaleString()}</strong>
      {e.stale && <strong className="text-warn">Recheck after changes</strong>}
    </div>
    <div className={grid}>
      <div><p className="text-muted">{label(e.origin)}</p><p className="whitespace-pre-wrap">{e.original}</p></div>
      <div><p className="text-muted">{e.reference ? label(e.reference) : e.provider ? e.provider + " / " + e.model : "Manual"}</p>
        {e.provider && <p className="font-semibold">Machine draft only. Check it against the original and save a manual alternative before citing it.</p>}
        <p className="whitespace-pre-wrap">{e.alternative}</p></div>
    </div>
    <p>{[e.speaker, e.listener, e.note].filter(Boolean).join(" / ")}</p>
    {e.machine_output && <details>
      <summary className="cursor-pointer">Check automatic changes · {e.adjustments?.join(", ")}</summary>
      <p className="text-muted">Original model output</p>
      <p className="whitespace-pre-wrap">{e.machine_output}</p>
    </details>}
    {e.warnings.map((w, i) => <p key={i} className="text-warn">{w}</p>)}
    {e.provider && !e.stale && <details>
      <summary className="cursor-pointer">Review and correct draft</summary>
      <textarea className="w-full rounded-lg border border-rule bg-sheet p-2" aria-label="Reviewed translation"
        maxLength={60000} value={revision} onChange={event => {
          revise(event.target.value);
          setReason("");
        }} />
      <label className="block">If a warning still applies, explain why the wording is intentional
        <input className={inputClass} maxLength={180} value={reason} onChange={event => setReason(event.target.value)} />
      </label>
      <Button variant="secondary" disabled={!revision.trim() || review.isPending || review.isSuccess}
        onClick={() => {
          if (confirm("Have you checked this translation against the original and reviewed all warnings?")) review.mutate();
        }}>Save reviewed alternative</Button>
      {review.isSuccess && <p role="status">Saved separately. The machine draft is unchanged.</p>}
      {review.error && <p role="alert">{review.error.message}</p>}
    </details>}
    <Button variant="ghost" disabled={remove.isPending} onClick={() => {
      if (confirm("Permanently delete this translation alternative?")) remove.mutate();
    }}>Remove alternative</Button>
    {remove.error && <p role="alert">{remove.error.message}</p>}
  </article>;
}
